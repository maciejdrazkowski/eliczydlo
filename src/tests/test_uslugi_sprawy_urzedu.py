"""Lista spraw urzędu (`uslugi.sprawy_urzedu`) i podgląd raty przed zapisem: pisma, kontrole, raty, interpretacje,
MDR i pełnomocnictwa w jednej liście z terminem. Daty i kwoty liczone ręcznie w komentarzach."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from eliczydlo.uslugi import postepowania as uslugi_postepowania
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import sprawy_urzedu
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat

DZISIAJ = date(2026, 11, 5)
ORGAN = "Urząd Skarbowy w Testowie"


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
    """Konfiguracja kompletna, jak w testach skrzynki korespondencji, żeby skrzynka nie zgłaszała braków."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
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


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. zakładana procedurą startu, tak jak w testach skrzynki spółki (`forma_prawna="sp_zoo"`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    yield cfg, polaczenie
    polaczenie.close()


def _zasiej(cfg, conn) -> int:
    """Pismo, kontrola i decyzja z ratą. Zwraca id pisma."""
    # Doręczenie bezpośrednie 02.11.2026 + 7 dni = 09.11.2026 (poniedziałek).
    pismo = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ=ORGAN, znak="WSO.1",
        sposob="bezposrednio", data_zdarzenia="2026-11-02", termin_rodzaj="dni", termin_liczba=7,
    )
    # Kontrola bez daty zakończenia: pozycja bez terminu.
    uslugi_postepowania.dodaj(
        conn, kontekst_testowy(), rodzaj="kontrola", organ=ORGAN, podatek="VAT",
        okres_od="2026-08", okres_do="2026-09", data_wszczecia="2026-10-01",
    )
    # Rata 20.12.2026 to niedziela, więc termin przesuwa się na poniedziałek 21.12.2026.
    decyzja_organu = decyzje_organu.dodaj(
        cfg, conn, kontekst=kontekst_testowy(), zobowiazanie="vat", okres="2026-10", rodzaj="podatek",
        data_decyzji="2026-11-03", doreczono=None, kwota="1000,00", raty=[("2026-12-20", "1000,00")],
    )
    assert decyzja_organu > 0
    return pismo


def _zasiej_trzy(conn, nip: str = NIP_TESTOWY) -> None:
    """Interpretacja, dwie informacje MDR i pełnomocnictwo: rodzaje, których nie ma w `_zasiej`."""
    kontekst = kontekst_testowy(nip=nip)
    # Złożenie 01.09.2026 + 3 miesiące (art. 14d § 1) = 01.12.2026, wtorek.
    uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst, znak="DKIS-2", zakres="Zakup usług", data_zlozenia="2026-09-01",
    )
    # Zdarzenie 01.11.2026 + 30 dni (art. 86c § 1) = 01.12.2026.
    uslugi_ordynacja.zapisz_mdr_schemat(conn, kontekst, rola="promotor", data_zdarzenia="2026-11-01")
    # Koniec roku 31.12.2026 + koniec czwartego miesiąca (art. 86j § 1) = 30.04.2027, piątek.
    uslugi_ordynacja.zapisz_mdr_stosowanie(
        conn, kontekst, koniec_okresu="2026-12-31", nsp="NSP-7", korzysc="1500,00",
    )
    uslugi_ordynacja.zapisz_pelnomocnictwo(
        conn, kontekst, rodzaj="ogolne", pelnomocnik="Jan Testowy", zakres="VAT",
        data_od="2026-01-01", data_do="2027-12-31",
    )


def _wezwanie(conn) -> int:
    """Wezwanie z terminem 7 dni: doręczenie bezpośrednie 02.11.2026, termin 09.11.2026."""
    return uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ=ORGAN, znak="WSO.1",
        sposob="bezposrednio", data_zdarzenia="2026-11-02", termin_rodzaj="dni", termin_liczba=7,
    )


def _pisma(cfg, conn) -> list[sprawy_urzedu.Sprawa]:
    return [s for s in sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ) if s.rodzaj == "pismo"]


def _sprawa(sprawy, rodzaj: str) -> sprawy_urzedu.Sprawa:
    wynik = [s for s in sprawy if s.rodzaj == rodzaj]
    assert len(wynik) == 1, wynik
    return wynik[0]


def test_lista_otwarte_z_terminem_rosnaco_potem_bez_terminu(cfg, conn):
    _zasiej(cfg, conn)
    sprawy = sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)
    assert [(s.rodzaj, s.termin) for s in sprawy] == [
        ("pismo", date(2026, 11, 9)),
        ("rata", date(2026, 12, 21)),
        ("kontrola", None),
    ]
    assert sprawy_urzedu.rodzaje(sprawy) == (("pismo", 1), ("kontrola", 1), ("rata", 1))


def test_termin_pisma_rowny_terminowi_pozycji_skrzynki(cfg, conn):
    pismo = _zasiej(cfg, conn)
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert "Korespondencja z urzędem" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    pozycja = {p.identyfikator: p for p in wynik.pozycje}[f"korespondencja:pismo:{pismo}:odpowiedz"]
    sprawa = next(s for s in sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ) if s.rodzaj == "pismo")
    assert sprawa.termin == pozycja.termin == date(2026, 11, 9)


def test_czynnosci_tylko_te_ktorych_usluga_nie_odmowi(cfg, conn):
    _zasiej(cfg, conn)
    czynnosci = {s.rodzaj: s.czynnosci for s in sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)}
    # Pismo doręczone bezpośrednio nie ma odbioru (dotyczy awizo, e-doręczeń i e-US), a odpowiedź,
    # załatwienie i unieważnienie są otwarte.
    assert czynnosci["pismo"] == ("odpowiedz", "zalatwione", "uniewaznij")
    assert czynnosci["kontrola"] == ("zakonczenie",)
    assert czynnosci["rata"] == ("zaplac_rate", "usun_decyzje")


def test_podglad_rat_suma_roznica_i_zgodnosc():
    # Trzy raty po 1000,00 dają 3000,00. Kwota dokumentu 3100,00, więc różnica 100,00 i raty nie są zgodne.
    wynik = decyzje_organu.podglad_rat(
        kwota="3 100,00",
        raty=[("2027-01-15", "1 000,00"), ("2027-02-15", "1 000,00"), ("2027-03-15", "1 000,00")],
    )
    assert wynik.suma_tekst == "3000,00"
    assert wynik.roznica_tekst == "100,00"
    assert wynik.zgodne is False


def test_doreczona_przed_terminem_bez_wydania_nie_jest_otwarta(cfg, conn):
    # Wniosek 15.01.2027, termin wydania 15.04.2027. Doręczenie 01.03.2027 jest przed tym terminem, więc stan
    # to „wydana w terminie” i sprawa nie czeka ani na termin, ani na wyjaśnienie.
    uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15",
    )
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(
        conn, kontekst_testowy(), wpis_id=1, data_doreczenia="2027-03-01",
    )
    sprawa = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=date(2027, 5, 1)), "interpretacja")
    assert sprawa.otwarta is False
    assert sprawa.termin is None
    assert sprawa.termin_tekst == "zamknięta"
    assert sprawa.opis.endswith("wydana w terminie")


def test_wydana_i_doreczona_nie_jest_otwarta(cfg, conn):
    # Wniosek 15.01.2027, wydanie 10.03.2027 (w terminie), doręczenie 12.03.2027. Nie zamknięty, ale nic już
    # nie czeka: zamknięcia odmawia usługa, więc klucza „zamknij” nie ma. Zmiana i dni wyłączone zostają.
    wpis = uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15",
    )
    uslugi_ordynacja.zapisz_wydanie_interpretacji(conn, kontekst_testowy(), wpis_id=wpis, data_wydania="2027-03-10")
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(conn, kontekst_testowy(), wpis_id=wpis, data_doreczenia="2027-03-12")
    sprawa = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=date(2027, 5, 1)), "interpretacja")
    assert sprawa.otwarta is False
    assert sprawa.termin is None
    assert "zamknij" not in sprawa.czynnosci
    assert "daty" not in sprawa.czynnosci
    assert sprawa.czynnosci == ("zmiana", "dni_wylaczone", "uniewaznij")


def test_doreczona_po_terminie_bez_wydania_czeka_na_wyjasnienie(cfg, conn):
    # Termin wydania 15.04.2027. Doręczenie 20.04.2027 jest po nim, a daty wydania nie ma: program nie wie,
    # czy wydano w terminie, więc sprawa jest otwarta z terminem, który minął.
    wpis = uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15",
    )
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(conn, kontekst_testowy(), wpis_id=wpis, data_doreczenia="2027-04-20")
    sprawa = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=date(2027, 5, 1)), "interpretacja")
    assert sprawa.otwarta is True
    assert sprawa.termin == date(2027, 4, 15)
    assert sprawa.termin_tekst == "po terminie"
    assert sprawa.czynnosci == ("daty", "zmiana", "dni_wylaczone", "uniewaznij")


def test_odpowiedz_w_terminie_zamyka_wezwanie(cfg, conn):
    # Wezwanie 02.11.2026 z terminem 09.11.2026. Nadanie w placówce 04.11.2026 zachowuje termin (art. 12 § 6 pkt 2).
    wezwanie = _wezwanie(conn)
    uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="do_organu", organ=ORGAN, znak="NASZ.1",
        sposob="placowka", data_zdarzenia="2026-11-04", odpowiedz_na=wezwanie,
    )
    pisma = _pisma(cfg, conn)
    assert len(pisma) == 2
    assert [s.wpis_id for s in pisma if s.otwarta] == []


@pytest.mark.parametrize(
    ("sposob", "nadanie", "dowod_w_czynnosciach"),
    [
        # E-doręczenie bez dowodu otrzymania nie zachowuje terminu (art. 12 § 6 pkt 1).
        ("e_doreczenie", "2026-11-04", True),
        # Nadanie 10.11.2026 jest po terminie 09.11.2026.
        ("placowka", "2026-11-10", False),
    ],
)
def test_odpowiedz_bez_zachowanego_terminu_zostaje_otwarta(cfg, conn, sposob, nadanie, dowod_w_czynnosciach):
    wezwanie = _wezwanie(conn)
    odpowiedz = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="do_organu", organ=ORGAN, znak="NASZ.1",
        sposob=sposob, data_zdarzenia=nadanie, odpowiedz_na=wezwanie,
    )
    nasza = next(s for s in _pisma(cfg, conn) if s.wpis_id == odpowiedz)
    assert nasza.otwarta is True
    assert nasza.termin is None
    assert ("dowod" in nasza.czynnosci) is dowod_w_czynnosciach
    assert "zalatwione" in nasza.czynnosci


def test_pelnomocnictwo_od_przyszlej_daty_jest_otwarte(cfg, conn):
    # Obowiązuje od 01.01.2027, a dziś jest 05.11.2026: jeszcze nie działa, ale nie wygasło.
    # Od 05.11.2026 do 31.12.2027 to 421 dni (365 do 05.11.2027 i 56 do 31.12.2027).
    uslugi_ordynacja.zapisz_pelnomocnictwo(
        conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Jan Testowy", zakres="VAT",
        data_od="2027-01-01", data_do="2027-12-31",
    )
    pelnomocnictwo = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ), "pelnomocnictwo")
    assert pelnomocnictwo.otwarta is True
    assert pelnomocnictwo.termin == date(2027, 12, 31)
    assert pelnomocnictwo.termin_tekst == "za 421 dni"
    assert pelnomocnictwo.waga == "Średni"


def test_odwolanie_z_przyszla_data_jest_terminem(cfg, conn):
    # Pełnomocnictwo do 31.12.2027. Odwołane z dniem 01.02.2027: przestaje działać tego dnia, więc termin to 01.02.2027.
    wpis = uslugi_ordynacja.zapisz_pelnomocnictwo(
        conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Jan Testowy", zakres="VAT",
        data_od="2026-01-01", data_do="2027-12-31",
    )
    uslugi_ordynacja.odwolaj_pelnomocnictwo(conn, kontekst_testowy(), wpis_id=wpis, data_odwolania="2027-02-01")
    pelnomocnictwo = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ), "pelnomocnictwo")
    assert pelnomocnictwo.otwarta is True
    assert pelnomocnictwo.termin == date(2027, 2, 1)
    assert pelnomocnictwo.czynnosci == ("uniewaznij",)


def test_pismo_z_doreczeniem_w_przyszlosci_nie_mowi_doreczono(cfg, conn):
    # Awizo 20.11.2026: doręczenie zastępcze z upływem 14. dnia od pierwszego zawiadomienia (art. 150 § 4) = 04.12.2026.
    uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ=ORGAN, znak="WSO.2",
        sposob="awizo", data_zdarzenia="2026-11-20",
    )
    pismo = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ), "pismo")
    assert pismo.opis.startswith("Doręczenie zastępcze nastąpi 04.12.2026")
    assert "Doręczono" not in pismo.opis


def test_119g_termin_tylko_gdy_okno_trwa(cfg, conn):
    # Doręczenie zawiadomienia 02.11.2026 + 14 dni (art. 81b § 1a) = 16.11.2026, poniedziałek.
    wpis = uslugi_postepowania.dodaj(
        conn, kontekst_testowy(), rodzaj="postepowanie_119g", organ=ORGAN, podatek="VAT",
        okres_od="2026-08", okres_do="2026-09", data_wszczecia="2026-10-01",
    )
    uslugi_postepowania.zapisz_doreczenie(conn, kontekst_testowy(), wpis_id=wpis, data_doreczenia="2026-11-02")
    w_oknie = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ), "kontrola")
    assert w_oknie.termin == date(2026, 11, 16)
    po_oknie = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=date(2026, 12, 28)), "kontrola")
    assert po_oknie.otwarta is True
    assert po_oknie.termin is None
    assert "minęło 16.11.2026" in po_oknie.opis


def test_mdr_korzystajacy_ma_opis_po_polsku(cfg, conn):
    # Zdarzenie 01.11.2026 + 30 dni (art. 86c § 1) = 01.12.2026.
    uslugi_ordynacja.zapisz_mdr_schemat(
        conn, kontekst_testowy(), rola="korzystajacy", data_zdarzenia="2026-11-01", podstawa="nie_poinformowany",
    )
    mdr = _sprawa(sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ), "mdr")
    assert mdr.opis == "Rola: korzystający"
    assert mdr.termin == date(2026, 12, 1)
    assert mdr.czynnosci == ("przekazano", "uniewaznij")


def test_trzy_brakujace_rodzaje_terminy_i_czynnosci(cfg, conn):
    _zasiej_trzy(conn)
    sprawy = sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)
    interpretacja = _sprawa(sprawy, "interpretacja")
    assert (interpretacja.otwarta, interpretacja.termin) == (True, date(2026, 12, 1))
    assert interpretacja.czynnosci == ("daty", "dni_wylaczone", "zamknij", "uniewaznij")
    mdr = [s for s in sprawy if s.rodzaj == "mdr"]
    assert [(s.termin, s.czynnosci) for s in mdr] == [
        (date(2026, 12, 1), ("przekazano", "uniewaznij")),
        (date(2027, 4, 30), ("przekazano", "uniewaznij")),
    ]
    pelnomocnictwo = _sprawa(sprawy, "pelnomocnictwo")
    assert (pelnomocnictwo.otwarta, pelnomocnictwo.termin) == (True, date(2027, 12, 31))
    assert pelnomocnictwo.czynnosci == ("odwolaj", "uniewaznij")
    assert [s.rodzaj for s in sprawy] == ["interpretacja", "mdr", "mdr", "pelnomocnictwo"]


def test_spolka_zoo_ma_te_same_rodzaje_spraw(spolka):
    cfg, conn = spolka
    _zasiej_trzy(conn, nip=NIP_TESTOWY_SPOLKA)
    sprawy = sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)
    assert sprawy_urzedu.rodzaje(sprawy) == (("interpretacja", 1), ("mdr", 2), ("pelnomocnictwo", 1))
    assert _sprawa(sprawy, "interpretacja").termin == date(2026, 12, 1)
