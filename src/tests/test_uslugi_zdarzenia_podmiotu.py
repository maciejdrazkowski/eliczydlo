"""Zdarzenia podmiotu spółki: daty wpisane przez człowieka, terminy z nich
w `terminy_podmiotu`, odmowy przepisu i kod PKD 2025 od 1.01.2027.

Wartości oczekiwane liczone ręcznie z przepisu, w komentarzach przy testach.
Spółka jest syntetyczna, z numerem testowym, bez danych prawdziwej firmy.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import pcc as podatki_pcc
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_ID_PKD = "pkd:2025:potwierdzenie"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z otwartym okresem obrotowym 2026, zamkniętym dniem bilansowym 31.12.2026."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka zdarzeń",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    yield cfg, conn
    conn.close()


def _kontekst():
    return kontekst_testowy("zdarzenie podmiotu", nip=NIP_TESTOWY_SPOLKA)


def _wpisy_zdarzen(conn: sqlite3.Connection) -> int:
    return len(dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA))


def _terminy(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> list[tuple[date, str]]:
    return [(t.data, t.opis) for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj)]


def test_kapital_ponizej_minimum_odmawia_bez_wpisu(spolka):
    """Kapitał 4 000 zł poniżej 5 000 zł: odmowa, zero wpisów w dzienniku."""
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="umowa_spolki",
            data=date(2027, 2, 20),
            kontekst=_kontekst(),
            forma="notarialna",
            kapital="4000",
            udzial="100",
        )
    assert blad.value.kod == "podmiot.kapital_ponizej_minimum"
    assert _wpisy_zdarzen(conn) == 0


def test_udzial_ponizej_50_zl_odmawia(spolka):
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="umowa_spolki",
            data=date(2027, 2, 20),
            kontekst=_kontekst(),
            forma="notarialna",
            kapital="5000",
            udzial="49,99",
        )
    assert blad.value.kod == "podmiot.udzial_ponizej_minimum"


def test_umowa_s24_bez_oplat_odmawia(spolka):
    """Brak opłat przy S24 to brak danej do PCC: odmowa, nie zero."""
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="umowa_spolki",
            data=date(2027, 2, 20),
            kontekst=_kontekst(),
            forma="s24",
            kapital="5000",
            udzial="50",
        )
    assert blad.value.kod == "podmiot.umowa_brak_oplat"


def test_umowa_s24_z_ujemnymi_oplatami_odmawia_bez_wpisu(spolka):
    """Ujemne opłaty powiększyłyby podstawę PCC ponad kapitał. Ręcznie: kapitał 5000 zł,
    opłaty -500 zł dają odmowę z kodem `podmiot.umowa_ujemne_oplaty` i zero nowych wpisów w dzienniku.

    MUTACJA-DOWOD: usunięcie sprawdzenia `oplaty_grosze < 0` przepuszcza zapis, test pada na odmowie."""
    _, conn = spolka
    przed = conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="umowa_spolki",
            data=date(2027, 2, 20),
            kontekst=_kontekst(),
            forma="s24",
            kapital="5000",
            udzial="50",
            oplaty="-500",
        )
    assert blad.value.kod == "podmiot.umowa_ujemne_oplaty"
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_umowa_s24_daje_pcc_przesuniety_na_dzien_roboczy(spolka):
    """Umowa S24 20.02.2027 (sobota), kapitał 5 000 zł, opłaty 350 zł.
    Podstawa 4 650 zł × 0,5 % = 23,25 zł → 23 zł (OP art. 63 § 1).
    14 dni od zawarcia: 6.03.2027 (sobota) → 8.03.2027 (poniedziałek)."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj="umowa_spolki",
        data=date(2027, 2, 20),
        kontekst=_kontekst(),
        forma="s24",
        kapital="5000",
        udzial="50",
        oplaty="350",
    )
    terminy = _terminy(cfg, conn, date(2027, 2, 22))
    assert any(d == date(2027, 3, 8) and "PCC od umowy spółki z 2027-02-20: 23 zł" in opis for d, opis in terminy)


def test_umowa_notarialna_bez_pozycji_pcc(spolka):
    """Przy akcie notarialnym PCC płaci notariusz: spółka nie dostaje pozycji."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj="umowa_spolki",
        data=date(2027, 2, 20),
        kontekst=_kontekst(),
        forma="notarialna",
        kapital="5000",
        udzial="50",
    )
    assert not any("PCC" in opis for _, opis in _terminy(cfg, conn, date(2027, 2, 22)))


def test_wpis_krs_daje_nip_i_crbr_nieprzesuwane(spolka):
    """Wpis 1.03.2027 (poniedziałek): NIP i REGON 21 dni kalendarzowych,
    CRBR 14 dni roboczych od dnia wpisu, bez przesunięcia (19.03 i 22.03)."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2027, 3, 1), kontekst=_kontekst())
    terminy = _terminy(cfg, conn, date(2027, 2, 26))
    assert (date(2027, 3, 22), "NIP i REGON po wpisie do KRS z 2027-03-01") in terminy
    assert any(d == date(2027, 3, 19) and opis.startswith("Zgłoszenie do CRBR") for d, opis in terminy)


def test_crbr_7_dni_roboczych_dla_zdarzen_do_9_11_2022(spolka):
    """Zbycie 9.11.2022 (środa): reguła sprzed ustawy z 7.10.2022 daje 7 dni roboczych. Ręcznie:
    10.11 (czwartek), 11.11 to święto, potem 14, 15, 16, 17, 18 i 21.11, czyli 21.11.2022."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zbycie_udzialow", data=date(2022, 11, 9), kontekst=_kontekst())
    assert (date(2022, 11, 21), "Zgłoszenie do CRBR po zbyciu udziałów z 2022-11-09") in _terminy(
        cfg, conn, date(2022, 11, 1)
    )


def test_crbr_14_dni_roboczych_od_10_11_2022(spolka):
    """Zbycie 10.11.2022 (czwartek): od tej daty art. 40 ustawy DU/2022/2185 daje 14 dni roboczych.
    Ręcznie: 11.11 to święto, więc 14, 15, 16, 17, 18, 21, 22, 23, 24, 25, 28, 29, 30.11 i 1.12.2022,
    czyli 1.12.2022."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zbycie_udzialow", data=date(2022, 11, 10), kontekst=_kontekst())
    assert (date(2022, 12, 1), "Zgłoszenie do CRBR po zbyciu udziałów z 2022-11-10") in _terminy(
        cfg, conn, date(2022, 11, 1)
    )


def test_crbr_przed_13_10_2019_daje_uwage_o_art_195(spolka):
    """Wpis 12.10.2019 jest przed wejściem w życie rozdziału 6 (13.10.2019). Art. 195 daje 9 miesięcy od tego dnia:
    13.10.2019 + 9 miesięcy = 13.07.2020. Termin minął, więc nie ma go w terminach, a uwaga o obowiązku jest.
    Przed poprawką test utrwalał, że obowiązku nie ma."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2019, 10, 12), kontekst=_kontekst())
    assert not any("CRBR" in opis for _, opis in _terminy(cfg, conn, date(2019, 10, 1)))
    assert "do 13.07.2020" in uslugi_skrzynka.uwaga_terminow(cfg, conn, date(2027, 1, 1))


def test_zbycie_udzialow_crbr_14_dni_roboczych(spolka):
    """Zbycie 3.03.2027: 14 dni roboczych = 23.03.2027 (bez przesunięcia)."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zbycie_udzialow", data=date(2027, 3, 3), kontekst=_kontekst())
    assert any(d == date(2027, 3, 23) and "zbyciu udziałów" in opis for d, opis in _terminy(cfg, conn, date(2027, 3, 4)))


def test_zmiana_krs_7_dni_bez_przesuniecia(spolka):
    """Zmiana zarządu 6.03.2027: 7 dni = 13.03.2027 (sobota), termin nieprzesuwany."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zmiana_krs", data=date(2027, 3, 6), kontekst=_kontekst())
    assert (date(2027, 3, 13), "Zgłoszenie zmiany do KRS z 2027-03-06") in _terminy(cfg, conn, date(2027, 3, 7))


def test_zmiana_krs_daje_aktualizacje_crbr_14_dni_roboczych(spolka):
    """Zmiana w KRS 6.03.2027 (sobota): 14 dni roboczych po dniu zdarzenia to 25.03.2027
    (8-12.03, 15-19.03, 22-25.03; w tym czasie nie ma świąt), termin nieprzesuwany. Dopisek mówi,
    że sama zmiana zarządu aktualizacji nie wywołuje."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zmiana_krs", data=date(2027, 3, 6), kontekst=_kontekst())
    terminy = _terminy(cfg, conn, date(2027, 3, 7))
    assert any(
        d == date(2027, 3, 25)
        and opis.startswith("Aktualizacja CRBR po zmianie w KRS z 2027-03-06")
        and "Sama zmiana składu zarządu" in opis
        for d, opis in terminy
    )


def test_wykreslenie_nie_daje_terminu_crbr(spolka):
    """Wykreślenie z KRS nie jest zdarzeniem z art. 60 ust. 1 i 1a: ustawa nie nakłada na nie zgłoszenia
    do CRBR, więc skrzynka nie dopisuje żadnego terminu CRBR."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wykreslenie", data=date(2027, 3, 1), kontekst=_kontekst())
    assert not any("CRBR" in opis for _, opis in _terminy(cfg, conn, date(2027, 2, 26)))


def test_zdarzenie_przed_rozdzialem_6_daje_uwage_o_art_195(spolka):
    """Wpis z 2.09.2019 też jest przed rozdziałem 6, więc obowiązek z art. 195 (do 13.07.2020) obowiązuje.
    Termin 14 dni roboczych nie wchodzi w grę: reguła CRBR zaczyna się 13.10.2019 (14 dni roboczych od 2.09.2019
    wypadłoby 20.09.2019, a przepis tego dnia jeszcze nie działał). Test utrwalał błędny brak obowiązku."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2019, 9, 2), kontekst=_kontekst())
    assert not any("CRBR" in opis for _, opis in _terminy(cfg, conn, date(2019, 9, 3)))
    assert "do 13.07.2020" in uslugi_skrzynka.uwaga_terminow(cfg, conn, date(2027, 1, 1))


def test_uchwala_daje_zatwierdzenie_zois_i_krs(spolka):
    """Rok 2026 (bilans 31.12.2026): ZOiS 85 dni po bilansie = 26.03.2027,
    zatwierdzenie 6 miesięcy = 30.06.2027, KRS 15 dni od uchwały 30.06.2027 = 15.07.2027."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj="uchwala_zatwierdzenia",
        data=date(2027, 6, 30),
        kontekst=_kontekst(),
        bilans_tekst="2026-12-31",
    )
    terminy = _terminy(cfg, conn, date(2027, 3, 1))
    assert any(d == date(2027, 3, 26) and "Zestawienie obrotów" in opis for d, opis in terminy)
    assert any(d == date(2027, 6, 30) and "Zatwierdzenie sprawozdania" in opis for d, opis in terminy)
    assert any(d == date(2027, 7, 15) and "Złożenie sprawozdania w KRS" in opis for d, opis in terminy)


def test_bez_uchwaly_wraca_brak_zamiast_terminu_krs(spolka):
    """Okres zamknięty bez uchwały: termin KRS niepoliczalny, a zdanie mówi, czego brakuje."""
    cfg, conn = spolka
    assert not any("w KRS" in opis for _, opis in _terminy(cfg, conn, date(2027, 6, 1)))
    uwaga = uslugi_skrzynka.uwaga_terminow(cfg, conn, date(2027, 6, 1))
    assert "uchwały zatwierdzającej" in uwaga


def test_uchwala_bez_dnia_bilansowego_odmawia(spolka):
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn, rodzaj="uchwala_zatwierdzenia", data=date(2027, 6, 30), kontekst=_kontekst()
        )
    assert blad.value.kod == "podmiot.uchwala_brak_bilansu"


def test_pusty_tekst_pola_to_brak_danej_a_nie_zle_dane(spolka):
    """Pusty kapitał z okna albo strony to brak danej (`umowa_brak_danych`),
    a nie napis, którego nie da się odczytać jako kwoty (`zle_dane`)."""
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="umowa_spolki",
            data=date(2027, 2, 20),
            kontekst=_kontekst(),
            forma="notarialna",
            kapital="  ",
            udzial="50",
        )
    assert blad.value.kod == "podmiot.umowa_brak_danych"
    assert _wpisy_zdarzen(conn) == 0


def test_dzien_bilansu_z_zlym_napisem_odmawia(spolka):
    """Dzień bilansowy w postaci innej niż RRRR-MM-DD to odmowa przed zapisem."""
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="uchwala_zatwierdzenia",
            data=date(2027, 6, 30),
            kontekst=_kontekst(),
            bilans_tekst="31.12.2026",
        )
    assert blad.value.kod == "podmiot.zle_dane"
    assert _wpisy_zdarzen(conn) == 0


def test_nieznany_rodzaj_odmawia(spolka):
    _, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="nie_ma_takiego", data=date(2027, 1, 5), kontekst=_kontekst())
    assert blad.value.kod == "podmiot.zdarzenie_nieznane"


def test_zmiana_krs_liczy_termin_od_dnia_zmiany_a_opis_to_mowi(spolka):
    """Zarząd zmieniony 1.03.2027 (poniedziałek), wniosek do KRS złożony 6.03.2027. Termin z art. 22 ust. 1
    ustawy o KRS to 7 dni od zdarzenia: 1.03 + 7 = 8.03.2027 (poniedziałek). CRBR z art. 60 ust. 1a pkt 1:
    14 dni roboczych od zdarzenia, 19.03.2027 (ta sama liczba co przy wpisie 1.03.2027). Opis pola mówi,
    że to dzień zmiany, a nie dzień złożenia wniosku, bo od niego liczy się termin."""
    cfg, conn = spolka
    assert "dzień zmiany" in uslugi_zdarzenia.RODZAJE["zmiana_krs"]
    assert "zgłoszenia" not in uslugi_zdarzenia.RODZAJE["zmiana_krs"]
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="zmiana_krs", data=date(2027, 3, 1), kontekst=_kontekst())
    terminy = _terminy(cfg, conn, date(2027, 3, 2))
    assert (date(2027, 3, 8), "Zgłoszenie zmiany do KRS z 2027-03-01") in terminy
    assert any(d == date(2027, 3, 19) and opis.startswith("Aktualizacja CRBR po zmianie w KRS z 2027-03-01") for d, opis in terminy)


def test_zmiana_kodu_pkd_po_potwierdzeniu_wraca_na_liste(spolka):
    """Potwierdzenie dotyczy kodu z chwili potwierdzenia (docstring modułu). Po zmianie kodu w konfiguracji
    z 62.01.Z na 62.02.Z pozycja PKD wraca na listę od 1.01.2027, a potwierdzenie starego kodu nie wystarcza."""
    cfg, conn = spolka
    spolka[0].dane_surowe["firma"]["pkd"] = "62.01.Z"
    uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=_kontekst())
    cfg.dane_surowe["firma"]["pkd"] = "62.02.Z"
    pozycje = {p.identyfikator for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 1)).pozycje}
    assert _ID_PKD in pozycje


def test_wycofanie_pomylki_zdejmuje_termin_i_zostawia_slad(spolka):
    """Wpis KRS z rokiem 2028 zamiast 2027: termin NIP to 1.03.2028 + 21 dni = 22.03.2028. Wycofanie zdejmuje go
    z terminów, a w dzienniku zostają oba wpisy: zdarzenie i wycofanie."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2028, 3, 1), kontekst=_kontekst())
    [(wpis_id, _)] = uslugi_zdarzenia.odczytaj_z_id(conn, "wpis_krs")
    assert (date(2028, 3, 22), "NIP i REGON po wpisie do KRS z 2028-03-01") in _terminy(cfg, conn, date(2028, 2, 1))
    uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id, kontekst=_kontekst())
    assert uslugi_zdarzenia.odczytaj(conn, "wpis_krs") == ()
    assert not any("2028-03-01" in opis for _, opis in _terminy(cfg, conn, date(2028, 2, 1)))
    assert len(dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA)) == 2


def test_wycofanie_dwa_razy_i_nieistniejacego_numeru_odmawia(spolka):
    _, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2027, 3, 1), kontekst=_kontekst())
    [(wpis_id, _)] = uslugi_zdarzenia.odczytaj_z_id(conn, "wpis_krs")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id + 100, kontekst=_kontekst())
    assert blad.value.kod == "podmiot.zdarzenie_nie_ma"
    uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id, kontekst=_kontekst())
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id, kontekst=_kontekst())
    assert blad.value.kod == "podmiot.zdarzenie_wycofane"
    assert len(dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA)) == 2


def test_wycofanie_w_cudzym_podmiocie_odmawia(spolka):
    _, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2027, 3, 1), kontekst=_kontekst())
    [(wpis_id, _)] = uslugi_zdarzenia.odczytaj_z_id(conn, "wpis_krs")
    with pytest.raises(BazaError):
        uslugi_zdarzenia.wycofaj(conn, wpis_id=wpis_id, kontekst=kontekst_testowy("wycofanie", nip=NIP_TESTOWY))
    assert len(uslugi_zdarzenia.odczytaj(conn, "wpis_krs")) == 1


def test_pcc_zaokragla_polowe_w_gore():
    """Podstawa 10 100 zł × 0,5 % = 50,50 zł → 51 zł (OP art. 63 § 1: 50 groszy i więcej w górę)."""
    assert podatki_pcc.podatek_od_umowy_spolki(1_010_000, 0, date(2027, 2, 20)) == 51


@pytest.mark.parametrize(("kapital_grosze", "podatek"), [(389_999, 20), (389_949, 19)])
def test_pcc_umowa_spolki_stawka_od_podstawy_zaokraglonej_do_zlotych(kapital_grosze, podatek):
    """3899,99 zł zaokrągla się do 3900 zł: 3900 × 0,5 % = 19,50 zł, połówka w górę: 20 zł.
    3899,49 zł to 3899 zł: 3899 × 0,5 % = 19,495 zł, czyli 19 zł (OP art. 63 § 1)."""
    assert podatki_pcc.podatek_od_umowy_spolki(kapital_grosze, 0, date(2027, 2, 20)) == podatek


def test_pkd_pozycja_od_1_stycznia_2027_i_potwierdzenie(spolka, monkeypatch):
    """Przed 1.01.2027 brak pozycji. Od tego dnia pozycja, aż do potwierdzenia
    kodu z konfiguracji. Potwierdzony kod znika z listy."""
    cfg, conn = spolka
    spolka[0].dane_surowe["firma"]["pkd"] = "62.01.Z"

    def pozycje(dzien: date) -> set[str]:
        return {p.identyfikator for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje}

    assert _ID_PKD not in pozycje(date(2026, 12, 31))
    assert _ID_PKD in pozycje(date(2027, 1, 1))
    uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=_kontekst())
    assert _ID_PKD not in pozycje(date(2027, 1, 1))
    assert len(dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA_PKD)) == 1


def test_pkd_pusty_w_konfiguracji_odmawia(spolka, monkeypatch):
    cfg, conn = spolka
    spolka[0].dane_surowe["firma"]["pkd"] = "  "
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=_kontekst())
    assert blad.value.kod == "podmiot.pkd_brak"
    assert len(dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA_PKD)) == 0


def test_uchwala_2028_krs_w_sobote_bez_przesuniecia(spolka):
    """Rok 2027 (bilans 31.12.2027), uchwała 30.06.2028: KRS 15 dni = 15.07.2028,
    sobota. Termin nieprzesuwany, więc zostaje 15.07.2028."""
    cfg, conn = spolka
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj="uchwala_zatwierdzenia",
        data=date(2028, 6, 30),
        kontekst=_kontekst(),
        bilans_tekst="2027-12-31",
    )
    assert date(2028, 7, 15).weekday() == 5
    assert any(d == date(2028, 7, 15) and "Złożenie sprawozdania w KRS" in opis for d, opis in _terminy(cfg, conn, date(2028, 7, 1)))


def test_zapis_zdarzenia_niesie_koperte_polecenia_w_dzienniku(spolka):
    """Wpis daty zdarzenia dostaje command_id, source i reason z koperty polecenia. Przed poprawką
    usługa nie wchodziła w operację, więc wszystkie trzy pola zostawały puste (NULL)."""
    _, conn = spolka
    kontekst = _kontekst()
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=date(2027, 3, 1), kontekst=kontekst)
    wpis = dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA)[-1]
    assert (wpis["command_id"], wpis["source"], wpis["reason"]) == (kontekst.command_id, "test", "zdarzenie podmiotu")


def test_potwierdzenie_pkd_niesie_koperte_polecenia_w_dzienniku(spolka, monkeypatch):
    """Potwierdzenie PKD dostaje command_id i reason z koperty polecenia (przed poprawką puste)."""
    cfg, conn = spolka
    spolka[0].dane_surowe["firma"]["pkd"] = "62.01.Z"
    kontekst = _kontekst()
    uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=kontekst)
    wpis = dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA_PKD)[-1]
    assert (wpis["command_id"], wpis["reason"]) == (kontekst.command_id, "zdarzenie podmiotu")


def test_pkd_z_konfiguracji_w_pamieci_bez_pliku(spolka):
    """Potwierdzenie PKD czyta kod z konfiguracji w pamięci: brak pliku na dysku nie jest błędem odczytu."""
    cfg_spolka, conn = spolka
    cfg = Konfiguracja(
        katalog_glowny=cfg_spolka.katalog_glowny,
        dane_surowe={"firma": {"nip": cfg_spolka.firma_nip, "pkd": "62.01.Z"}},
    )
    assert uslugi_zdarzenia.potwierdz_pkd(cfg, conn, kontekst=_kontekst()).pkd == "62.01.Z"


def test_zapis_zdarzenia_odmawia_bazy_innego_podmiotu(spolka):
    """Kontekst z NIP innego podmiotu niż baza: odmowa przed zapisem. Przed poprawką zapis przechodził."""
    _, conn = spolka
    with pytest.raises(BazaError):
        uslugi_zdarzenia.zapisz_zdarzenie(
            conn,
            rodzaj="wpis_krs",
            data=date(2027, 3, 1),
            kontekst=kontekst_testowy("zdarzenie podmiotu", nip=NIP_TESTOWY),
        )
    assert _wpisy_zdarzen(conn) == 0
