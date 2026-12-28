"""Pozycje skrzynki z rejestrów korespondencji z organem (Ordynacja podatkowa).

Każda pozycja ma stabilny identyfikator i termin z przepisu. Oczekiwane daty liczone ręcznie
(komentarze przy testach): art. 12 § 1 i § 5, art. 14d § 1, art. 14o § 1, art. 150 § 4.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    """Konfiguracja KOMPLETNA, bez braków w `config.toml`. Braki mają
    własny test (`test_brak_pola_config_daje_pozycje_zablokowana`) i
    zaśmiecałyby wszystkie pozostałe pięcioma pozycjami tła."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            # Wczytany config dostaje ścieżki z domyślnymi wartościami; ta konfiguracja składana wprost musi je mieć sama,
            # bo zgłoszenia ZWUA sprawdzają katalog eksportu (`[sciezki] eksport`).
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


DZISIAJ = date(2027, 3, 1)


def _pozycje(cfg, conn, dzisiaj=DZISIAJ):
    # `skrzynka_pracy` łapie wyjątek każdego źródła i zapisuje go w `bledy_zrodel`. Bez tej kontroli
    # testy negatywne przechodzą także wtedy, gdy korespondencja się wywróciła i pozycji po prostu brak.
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert "Korespondencja z urzędem" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    return {p.identyfikator: p for p in wynik.pozycje}


def test_interpretacja_bez_wydania_w_terminie_pokazuje_termin_wydania(cfg, conn):
    # Wniosek 15.01.2027 -> termin wydania 15.04.2027 (art. 14d § 1, 3 miesiące).
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    pozycja = _pozycje(cfg, conn)["korespondencja:interpretacja:1:wydanie"]
    assert pozycja.termin == date(2027, 4, 15)
    assert pozycja.kategoria == "Terminy"


def test_interpretacja_bez_daty_po_terminie_pyta_zamiast_zakladac_milczenie(cfg, conn):
    # Termin 15.04.2027 minął, a nie wpisano ani wydania, ani doręczenia: program pyta, nie orzeka o milczeniu.
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    pozycje = _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20))
    pozycja = pozycje["korespondencja:interpretacja:1:wydanie-brak"]
    assert pozycja.termin == date(2027, 4, 15)
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert "Program nie zakłada ani wydania, ani milczenia" in pozycja.zdanie
    assert "obowiązuje" not in pozycja.zdanie
    assert "korespondencja:interpretacja:1:milczaca" not in pozycje


def test_interpretacja_wydana_po_terminie_jest_milczaca_od_dnia_nastepnego(cfg, conn):
    # Termin 15.04.2027. Wydanie 16.04.2027, czyli po terminie: art. 14o § 1 -> milcząca od 16.04.2027.
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    uslugi_ordynacja.zapisz_wydanie_interpretacji(conn, kontekst_testowy(), wpis_id=1, data_wydania="2027-04-16")
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20))["korespondencja:interpretacja:1:milczaca"]
    assert pozycja.termin == date(2027, 4, 16)
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert "wydano 2027-04-16 po terminie 2027-04-15" in pozycja.zdanie
    # Wydanie jest już w rejestrze, więc podpowiedź nie proponuje zamknięcia jako przyjętego milczenia.
    assert "przyjeta_milczaca" not in pozycja.naprawa


def test_zamkniety_wniosek_nie_ma_pozycji_terminowych(cfg, conn):
    # Przyjęcie milczenia 16.04.2027 zamyka wniosek: po terminie nie ma już ani pytania, ani milczenia.
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    uslugi_ordynacja.zamknij_wniosek(conn, kontekst_testowy(), wpis_id=1,
                                     zamkniecie="przyjeta_milczaca", data_zamkniecia="2027-04-16")
    pozycje = _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20))
    assert not [klucz for klucz in pozycje if klucz.startswith("korespondencja:interpretacja:1:")]


def test_doreczona_interpretacja_nie_ma_pozycji(cfg, conn):
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(conn, kontekst_testowy(), wpis_id=1,
                                                     data_doreczenia="2027-02-01")
    assert not [k for k in _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20)) if "interpretacja" in k]


def test_awizo_do_odebrania_ma_termin_doreczenia_15_02(cfg, conn):
    # Pierwsze awizo 1.02.2027, 14 dni -> doręczone 15.02.2027 (art. 150 § 4).
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="awizo", data_zdarzenia="2027-02-01")
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 2, 10))["korespondencja:pismo:1:odbior"]
    assert pozycja.termin == date(2027, 2, 15)


def test_odebrane_awizo_znika_z_pozycji(cfg, conn):
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="awizo", data_zdarzenia="2027-02-01")
    uslugi_ordynacja.zapisz_odbior_pisma(conn, kontekst_testowy(), wpis_id=1, data_odebrania="2027-02-09")
    assert "korespondencja:pismo:1:odbior" not in _pozycje(cfg, conn, dzisiaj=date(2027, 2, 10))


def test_wezwanie_bez_odpowiedzi_po_terminie_jest_do_decyzji(cfg, conn):
    # Doręczenie 10.03.2027, 7 dni -> termin 17.03.2027. Dzisiaj 18.03: po terminie, brak odpowiedzi.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 3, 18))["korespondencja:pismo:1:odpowiedz"]
    assert pozycja.termin == date(2027, 3, 17)
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.tytul == "Termin na odpowiedź minął"


def test_awizo_bez_odbioru_mowi_o_doreczeniu_zastepczym_i_prosi_o_date_odbioru(cfg, conn):
    # Awizo 1.03.2026, 14 dni -> doręczenie zastępcze 15.03.2026 (art. 150 § 4). Termin 7 dni od doręczenia:
    # 22.03.2026 to niedziela, więc przechodzi na 23.03.2026. Odbioru nie wpisano; dzisiaj 20.03.2026.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="awizo", data_zdarzenia="2026-03-01",
                                         termin_rodzaj="dni", termin_liczba=7)
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2026, 3, 20))["korespondencja:pismo:1:odpowiedz"]
    assert pozycja.termin == date(2026, 3, 23)
    assert "doręczenie zastępcze" in pozycja.zdanie
    assert "datę odbioru" in pozycja.zdanie
    assert "ordynacja pismo odbior --id 1" in pozycja.zdanie


def test_odpowiedz_e_doreczeniem_bez_dowodu_niesie_dopisek_i_polecenie_odbioru(cfg, conn):
    # E-doręczenie wpłynąło 10.03.2027 bez odbioru: doręczone 25.03.2027 (14 dni od wpłynięcia, art. 42 ust. 2 ustawy
    # o doręczeniach elektronicznych), termin 7 dni to 01.04.2027 (czwartek). Odpowiedź nadana 30.03.2027 bez dowodu
    # otrzymania nie zachowuje terminu (art. 12 § 6 pkt 1), więc pozycja jest `odpowiedz-niezachowana`. Dzisiaj 31.03.2027.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="e_doreczenie", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd",
                                         znak="nasz", sposob="e_doreczenie", data_zdarzenia="2027-03-30",
                                         odpowiedz_na=1)
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 3, 31))["korespondencja:pismo:1:odpowiedz-niezachowana"]
    assert pozycja.termin == date(2027, 4, 1)
    assert "doręczenie zastępcze" in pozycja.zdanie
    assert "ordynacja pismo odbior --id 1" in pozycja.zdanie


def test_odebrane_awizo_nie_mowi_o_doreczeniu_zastepczym(cfg, conn):
    # Odbiór 10.03.2026 daje doręczenie w chwili odbioru (10.03.2026), więc dopisku nie ma.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="awizo", data_zdarzenia="2026-03-01",
                                         termin_rodzaj="dni", termin_liczba=7)
    uslugi_ordynacja.zapisz_odbior_pisma(conn, kontekst_testowy(), wpis_id=1, data_odebrania="2026-03-10")
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2026, 3, 11))["korespondencja:pismo:1:odpowiedz"]
    assert "doręczenie zastępcze" not in pozycja.zdanie


def test_wezwanie_z_odpowiedzia_nie_ma_pozycji(cfg, conn):
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd",
                                         znak="nasz", sposob="placowka", data_zdarzenia="2027-03-17",
                                         odpowiedz_na=1)
    assert not [k for k in _pozycje(cfg, conn, dzisiaj=date(2027, 3, 18)) if k.endswith(":odpowiedz")]


def test_cel_nawigacji_korespondencji_ma_ekran_na_stronie(cfg, conn):
    # Pozycje Skrzynki z korespondencji mają cel „Korespondencja z urzędem”. Słownik okna sprawdza
    # `test_gui_skrzynka.py`, bo wymaga PySide6. Gdy słownik nie zna tej etykiety, przycisk jest włączony i po kliknięciu nic się nie dzieje (uwagi KORESP-3#4 i KORESP-4#1).
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15")
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    pozycje = [p for p in _pozycje(cfg, conn, dzisiaj=date(2027, 3, 18)).values() if p.zrodlo == "Korespondencja"]
    assert pozycje
    assert {p.cel_nawigacji for p in pozycje} == {"Korespondencja z urzędem"}

    from eliczydlo.web.trasy.skrzynka import CELE_SKRZYNKI

    assert CELE_SKRZYNKI["Korespondencja z urzędem"] == "korespondencja_urzedu"


def test_odpowiedz_elektroniczna_bez_dowodu_nie_zdejmuje_terminu(cfg, conn):
    # Wezwanie doręczone 10.03.2027, 7 dni: termin 17.03.2027. Odpowiedź e-doręczeniem nadana 16.03 bez dowodu
    # otrzymania nie zachowuje terminu (art. 12 § 6 pkt 1), więc pozycja ma zostać, z innym opisem.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd",
                                         znak="nasz", sposob="e_doreczenie", data_zdarzenia="2027-03-16",
                                         odpowiedz_na=1)
    pozycje = _pozycje(cfg, conn, dzisiaj=date(2027, 3, 16))
    assert "korespondencja:pismo:1:odpowiedz" not in pozycje
    assert pozycje["korespondencja:pismo:1:odpowiedz-niezachowana"].kategoria == "Do decyzji"


def test_odpowiedz_sprzed_wezwania_odmawia_i_nie_wchodzi_do_rejestru(conn):
    # Wezwanie z 10.03.2027 (termin 7 dni). Odpowiedź z 16.03.2026 to literówka w roku: nie da się jej nadać przed
    # wezwaniem, więc odmowa idzie przed zapisem. Odpowiedź tego samego dnia co wezwanie przechodzi (granica włączona).
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd",
                                             znak="nasz", sposob="placowka", data_zdarzenia="2026-03-16",
                                             odpowiedz_na=1)
    assert blad.value.kod == "ordynacja.odpowiedz_przed_wezwaniem"
    assert conn.execute("SELECT COUNT(*) FROM pismo_organu WHERE kierunek = 'do_organu'").fetchone()[0] == 0

    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd",
                                         znak="nasz", sposob="placowka", data_zdarzenia="2027-03-10",
                                         odpowiedz_na=1)
    assert conn.execute("SELECT COUNT(*) FROM pismo_organu WHERE kierunek = 'do_organu'").fetchone()[0] == 1


def test_pelnomocnictwo_konczace_sie_w_ciagu_30_dni_jest_w_skrzynce(cfg, conn):
    uslugi_ordynacja.zapisz_pelnomocnictwo(conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Anna",
                                           zakres="wszystko", data_od="2027-01-01", data_do="2027-03-20")
    assert "korespondencja:pelnomocnictwo:1:koniec" in _pozycje(cfg, conn, dzisiaj=DZISIAJ)


def test_pelnomocnictwo_bezterminowe_nie_ma_pozycji(cfg, conn):
    uslugi_ordynacja.zapisz_pelnomocnictwo(conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Anna",
                                           zakres="wszystko", data_od="2027-01-01")
    assert not [k for k in _pozycje(cfg, conn, dzisiaj=DZISIAJ) if "pelnomocnictwo" in k]


def test_mdr_poinformowany_bez_daty_otrzymania_prosi_o_date_nie_zgaduje_terminu(cfg, conn):
    # Wiersz sprzed migracji 0428: korzystający poinformowany o obowiązku, bez daty otrzymania. Termin 14 dni
    # (art. 86c § 5) nie jest znany, więc pozycja nie ma terminu i prosi o datę, zamiast go wyliczać.
    conn.execute(
        "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia) "
        "VALUES ('schemat', 'korzystajacy', 'poinformowany_o_obowiazku', '2026-10-01')"
    )
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 5, 20))["korespondencja:mdr:1"]
    assert pozycja.termin is None
    assert pozycja.kategoria == "Do decyzji"
    assert "otrzymania" in pozycja.tytul


def test_mdr_poinformowany_z_data_otrzymania_liczy_14_dni_po_informacji(cfg, conn):
    # Zdarzenie 1.10.2026 (termin z § 1 to 2.11.2026). Informacja otrzymana 10.05.2027: termin z § 5 to 24.05.2027,
    # późniejszy od terminu z § 1, więc wchodzi. Dziś 20.05.2027: jeszcze w terminie.
    uslugi_ordynacja.zapisz_mdr_schemat(
        conn, kontekst_testowy(), rola="korzystajacy", data_zdarzenia="2026-10-01",
        podstawa="poinformowany_o_obowiazku", data_otrzymania="2027-05-10",
    )
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2027, 5, 20))["korespondencja:mdr:1"]
    assert pozycja.termin == date(2027, 5, 24)
    assert pozycja.kategoria == "Terminy"


def test_mdr_schemat_po_terminie_jest_do_decyzji(cfg, conn):
    # Zdarzenie 1.10.2026 -> termin 2.11.2026 (30 dni z przesunięciem, art. 12 § 5). Dzisiaj 3.11: po terminie.
    uslugi_ordynacja.zapisz_mdr_schemat(conn, kontekst_testowy(), rola="promotor", data_zdarzenia="2026-10-01")
    pozycja = _pozycje(cfg, conn, dzisiaj=date(2026, 11, 3))["korespondencja:mdr:1"]
    assert pozycja.termin == date(2026, 11, 2)
    assert pozycja.kategoria == "Do decyzji"


def test_unieważnione_wezwanie_nie_wraca_do_skrzynki_po_terminie(cfg, conn):
    # Wezwanie 10.03.2027, 7 dni: termin 17.03.2027. Pomyłkowy wpis unieważniony 11.03: po terminie nie ma pozycji.
    uslugi_ordynacja.zapisz_pismo_organu(conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd",
                                         znak="WSO.1", sposob="bezposrednio", data_zdarzenia="2027-03-10",
                                         termin_rodzaj="dni", termin_liczba=7)
    assert "korespondencja:pismo:1:odpowiedz" in _pozycje(cfg, conn, dzisiaj=date(2027, 3, 18))
    uslugi_ordynacja.uniewaznij_wpis(conn, kontekst_testowy(), rejestr="pismo", wpis_id=1,
                                     data_uniewaznienia="2027-03-11", powod="literówka w dacie")
    assert "korespondencja:pismo:1:odpowiedz" not in _pozycje(cfg, conn, dzisiaj=date(2027, 3, 18))


def test_unieważniony_wniosek_nie_pyta_o_wydanie_po_terminie(cfg, conn):
    # Wniosek 15.01.2027 z błędną datą złożenia. Po terminie 15.04.2027 program nie pyta o wydanie dla wpisu pomyłkowego.
    uslugi_ordynacja.zapisz_interpretacje(conn, kontekst_testowy(), znak="DKIS-1", zakres="x",
                                          data_zlozenia="2027-01-15")
    assert "korespondencja:interpretacja:1:wydanie-brak" in _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20))
    uslugi_ordynacja.uniewaznij_wpis(conn, kontekst_testowy(), rejestr="interpretacja", wpis_id=1,
                                     data_uniewaznienia="2027-04-16", powod="zła data złożenia")
    assert not [k for k in _pozycje(cfg, conn, dzisiaj=date(2027, 4, 20)) if k.startswith("korespondencja:interpretacja:1:")]


def test_unieważnione_pelnomocnictwo_nie_konczy_sie_w_skrzynce(cfg, conn):
    uslugi_ordynacja.zapisz_pelnomocnictwo(conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Anna",
                                           zakres="wszystko", data_od="2027-01-01", data_do="2027-03-20")
    assert "korespondencja:pelnomocnictwo:1:koniec" in _pozycje(cfg, conn, dzisiaj=DZISIAJ)
    uslugi_ordynacja.uniewaznij_wpis(conn, kontekst_testowy(), rejestr="pelnomocnictwo", wpis_id=1,
                                     data_uniewaznienia="2027-03-02", powod="pomyłka w pełnomocniku")
    assert "korespondencja:pelnomocnictwo:1:koniec" not in _pozycje(cfg, conn, dzisiaj=DZISIAJ)
