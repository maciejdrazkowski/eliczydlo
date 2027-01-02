"""Sprzedaż wysyłkowa do UE: miejsce WSTO, IOSS, terminy OSS i IOSS, procedury i zestawienie IOSS.

Wartości z tabeli przykładów kroku N04-4-8 (8.1-8.26), przepisane z opisu. Dane są fikcyjne.
Rachunki idą na prawdziwych przepisach, a zapisy na bazie z migracjami programu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import baza_sme, usluga_procedury
from eliczydlo.moduly.vat.dane_procedury import (
    CofnijZlozenieProcedury,
    DaneIoss,
    DaneWsto,
    ZacznijProcedure,
    ZakonczProcedure,
    ZapiszIoss,
    ZlozProcedure,
)
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.reguly_procedury import (
    KLUCZ_ZAWIADOMIENIA_WSTO,
    PANSTWO_KONSUMPCJI,
    POLSKA,
    WYBOR_IOSS_DOSTEPNA,
    WYBOR_MIEJSCA_WSTO,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.potwierdzenie import sprawdz, skrot
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CZYNNY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


def _wsto(
    dzien: date,
    *,
    poprzedni: Decimal = Decimal(0),
    przed: Decimal = Decimal(0),
    ta: Decimal = Decimal(0),
    siedziba: bool = True,
    stale: bool = False,
    wysylka: bool = True,
    wybor: date | None = None,
    oss: bool = False,
) -> Obliczenie:
    d = DaneWsto(
        poprzedni_rok=poprzedni,
        biezacy_przed=przed,
        ta_dostawa=ta,
        siedziba_tylko_pl=siedziba,
        stale_miejsce_ue=stale,
        wysylka_z_pl=wysylka,
        wybor_konsumpcji=wybor,
        oss=oss,
    )
    return policz(WYBOR_MIEJSCA_WSTO, d, cechy=CZYNNY, na_dzien=dzien, przepisy=PRZEPISY)


def _miejsce(obliczenie: Obliczenie) -> str:
    wartosc = obliczenie.ustalenie("miejsce").wartosc
    assert isinstance(wartosc, str)
    return wartosc


def _ioss(dzien: date, wartosc: str, *, z_trzeciego: bool = True, cechy: Cechy = CZYNNY) -> bool:
    obliczenie = policz(
        WYBOR_IOSS_DOSTEPNA,
        DaneIoss(wartosc_przesylki=Decimal(wartosc), z_panstwa_trzeciego=z_trzeciego),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )
    wynik = obliczenie.ustalenie("ioss").wartosc
    assert isinstance(wynik, bool)
    return wynik


def _termin(klucz: str, zdarzenie: date) -> date:
    return PRZEPISY.termin(klucz, zdarzenie).dzien


# --- miejsce dostawy WSTO (art. 22a) ------------------------------------------------------------


def test_8_1_przed_progiem_suma_41999_99_zostaje_w_polsce() -> None:
    obliczenie = _wsto(date(2027, 1, 15), przed=Decimal("41000.00"), ta=Decimal("999.99"))
    assert obliczenie.kwota("wsto.biezacy_z_dostawa").wartosc == Decimal("41999.99")
    assert _miejsce(obliczenie) == POLSKA


def test_8_2_progu_42000_nie_przekracza_i_zostaje_w_polsce() -> None:
    obliczenie = _wsto(date(2027, 1, 15), przed=Decimal("41000.00"), ta=Decimal("1000.00"))
    assert obliczenie.kwota("wsto.biezacy_z_dostawa").wartosc == Decimal("42000.00")
    assert _miejsce(obliczenie) == POLSKA


def test_8_3_dostawa_1000_01_przekracza_prog_i_idzie_do_panstwa_konsumpcji() -> None:
    obliczenie = _wsto(date(2027, 1, 15), przed=Decimal("41000.00"), ta=Decimal("1000.01"))
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI


def test_8_4_przekroczenie_w_poprzednim_roku_wylacza_wyjatek() -> None:
    obliczenie = _wsto(date(2027, 1, 15), poprzedni=Decimal("42000.01"), ta=Decimal("100.00"))
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI


def test_8_5_wybor_przed_dostawa_dziala_i_zawiadomienie_do_10_lutego() -> None:
    obliczenie = _wsto(
        date(2027, 2, 1), poprzedni=Decimal(0), przed=Decimal("41000.00"), ta=Decimal("999.99"), wybor=date(2027, 1, 10)
    )
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI
    termin = obliczenie.termin(KLUCZ_ZAWIADOMIENIA_WSTO)
    assert termin is not None
    assert termin.dzien == date(2027, 2, 10)


def test_8_6_wybor_po_dniu_dostawy_jeszcze_nie_dziala() -> None:
    obliczenie = _wsto(
        date(2027, 2, 1), przed=Decimal("41000.00"), ta=Decimal("999.99"), wybor=date(2027, 2, 2)
    )
    assert _miejsce(obliczenie) == POLSKA


def test_8_7_oss_31_12_2026_bez_wyboru_nie_dziala_przed_2027() -> None:
    obliczenie = _wsto(date(2026, 12, 31), ta=Decimal("100.00"), oss=True)
    assert _miejsce(obliczenie) == POLSKA


def test_8_8_oss_1_01_2027_liczy_sie_jak_wybor() -> None:
    obliczenie = _wsto(date(2027, 1, 1), ta=Decimal("100.00"), oss=True)
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI


def test_8_9_stale_miejsce_w_ue_od_2027_wylacza_wyjatek() -> None:
    obliczenie = _wsto(date(2027, 1, 1), ta=Decimal("100.00"), stale=True)
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI


def test_8_10_wysylka_z_innego_panstwa_ue_od_2027_wylacza_wyjatek() -> None:
    obliczenie = _wsto(date(2027, 1, 1), ta=Decimal("100.00"), wysylka=False)
    assert _miejsce(obliczenie) == PANSTWO_KONSUMPCJI


def test_8_22_wsto_26_08_2026_najstarszy_dzien_zostaje_w_polsce() -> None:
    obliczenie = _wsto(date(2026, 8, 26), ta=Decimal("100.00"))
    assert _miejsce(obliczenie) == POLSKA


# --- IOSS (art. 138a, 138b) ---------------------------------------------------------------------


def test_8_15_przesylka_149_99_i_150_00_mieszcza_sie_a_150_01_nie() -> None:
    assert _ioss(date(2027, 3, 1), "149.99") is True
    assert _ioss(date(2027, 3, 1), "150.00") is True
    assert _ioss(date(2027, 3, 1), "150.01") is False


def test_8_16_firma_zwolniona_do_2026_moze_korzystac_z_ioss() -> None:
    assert _ioss(date(2026, 12, 31), "100", cechy=ZWOLNIONY) is True


def test_8_17_firma_zwolniona_od_2027_dostaje_odmowe_ioss_zwolniony() -> None:
    with pytest.raises(Odmowa) as blad:
        _ioss(date(2027, 1, 1), "100", cechy=ZWOLNIONY)
    assert blad.value.kod == "vat.ioss_zwolniony"


def test_8_18_towar_z_ue_nie_moze_isc_ioss() -> None:
    assert _ioss(date(2027, 3, 1), "100", z_trzeciego=False) is False


# --- terminy OSS, IOSS i zawiadomienia (art. 130c, 130d, 138g) ---------------------------------


def test_8_11_oss_za_pierwszy_kwartal_2027_do_30_kwietnia() -> None:
    assert _termin("vat.oss_deklaracja", date(2027, 3, 31)) == date(2027, 4, 30)


def test_8_12_oss_za_trzeci_kwartal_2027_niedziela_bez_przesuniecia() -> None:
    assert _termin("vat.oss_deklaracja", date(2027, 9, 30)) == date(2027, 10, 31)


def test_8_13_ioss_za_styczen_2027_niedziela_bez_przesuniecia() -> None:
    assert _termin("vat.ioss_deklaracja", date(2027, 1, 31)) == date(2027, 2, 28)


def test_8_14_ewidencja_oss_dostaw_2027_do_31_12_2037() -> None:
    assert _termin("vat.oss_ewidencja", date(2027, 6, 1)) == date(2037, 12, 31)


# --- procedury i zapisy na bazie ----------------------------------------------------------------


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield conn
    finally:
        conn.close()


def _kontekst(conn: sqlite3.Connection, teraz: datetime) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=Zegar(staly=teraz))


def _rejestracja(k: Kontekst, procedura: Procedura, od: date) -> None:
    usluga_procedury.zacznij_procedure(
        k, ZacznijProcedure(procedura=procedura, numer="PL1", od=od, posrednik=None, panstwo="PL")
    )


def test_8_19_ioss_do_31_03_2027_wpis_za_kwiecien_poza_oknem(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 5, 10, 0, tzinfo=WARSZAWA))
    with transakcja(baza):
        baza_sme.nowe_okno(
            baza,
            Procedura.IOSS,
            date(2027, 1, 1),
            {"numer": "IM1", "uprzednie_powiadomienie": None, "posrednik": None, "panstwo": "PL", "data_zgloszenia": None},
            teraz=datetime(2026, 12, 20, 10, 0, tzinfo=WARSZAWA),
        )
        baza_sme.zakoncz(baza, Procedura.IOSS, date(2027, 3, 31))
    with pytest.raises(Odmowa) as blad:
        usluga_procedury.zapisz_ioss(
            k,
            ZapiszIoss(
                okres=Okres.miesiac(2027, 4),
                kraj="DE",
                stawka=Decimal("19"),
                waluta="EUR",
                podstawa=Decimal("100.00"),
                podatek=Decimal("19.00"),
            ),
        )
    assert blad.value.kod == "vat.ioss_poza_oknem"


def test_8_20_druga_rejestracja_oss_na_te_same_dni_nakladanie(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0, tzinfo=WARSZAWA))
    _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    with pytest.raises(Odmowa) as blad:
        _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    assert blad.value.kod == "vat.procedura_trwa"


def test_8_21_drugie_odnotowanie_tego_samego_kwartalu_odmawia(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 20, 10, 0, tzinfo=WARSZAWA))
    _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    usluga_procedury.zloz_procedure(
        k, ZlozProcedure(procedura=Procedura.OSS, okres=Okres.kwartal(2027, 1), dzien=date(2027, 4, 20), identyfikator="A1")
    )
    with pytest.raises(Odmowa) as blad:
        usluga_procedury.zloz_procedure(
            k,
            ZlozProcedure(procedura=Procedura.OSS, okres=Okres.kwartal(2027, 1), dzien=date(2027, 4, 20), identyfikator="A2"),
        )
    assert blad.value.kod == "vat.procedura_zlozona"


def test_8_23_oss_w_kwartale_bez_sprzedazy_daje_zobowiazanie(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 1, 10, 0, tzinfo=WARSZAWA))
    _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    zobowiazania = usluga_procedury.zobowiazania_oss(k, Okres.miesiac(2027, 4))
    assert len(zobowiazania) == 1
    (zobowiazanie,) = zobowiazania
    assert zobowiazanie.klucz == "vat.oss"
    assert zobowiazanie.encja_id == "2027-K1"
    assert zobowiazanie.termin.dzien == date(2027, 4, 30)
    assert zobowiazanie.kwota is None
    assert zobowiazanie.powod_braku_kwoty is not None
    assert zobowiazanie.powod_braku_kwoty.kod == "vat.oss_bez_kwoty"


def test_8_24_rozpoczecie_procedury_sme_odsyla_do_innej_operacji(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0, tzinfo=WARSZAWA))
    with pytest.raises(Odmowa) as blad:
        _rejestracja(k, Procedura.SME, date(2027, 1, 1))
    assert blad.value.kod == "vat.procedura_sme"


def test_8_25_zmiana_daty_po_podgladzie_daje_nieaktualne_bez_zapisu(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 2, 10, 0, tzinfo=WARSZAWA))
    podglad = usluga_procedury.podglad_zacznij(
        k, ZacznijProcedure(procedura=Procedura.OSS, numer="PL1", od=date(2027, 4, 1), posrednik=None, panstwo="PL")
    )
    assert podglad.od == date(2027, 4, 1)
    assert podglad.skutki
    # Potwierdzony jest podgląd od 1.04, a zapis idzie z 2.04, więc skrót nie pasuje.
    potwierdzony = replace(k, potwierdzony_podglad=skrot(podglad))
    nowy = usluga_procedury.podglad_zacznij(
        potwierdzony,
        ZacznijProcedure(procedura=Procedura.OSS, numer="PL1", od=date(2027, 4, 2), posrednik=None, panstwo="PL"),
    )
    with pytest.raises(Odmowa) as blad:
        sprawdz(potwierdzony, nowy)
    assert blad.value.kod == "potwierdzenie.nieaktualne"
    assert baza_sme.okna(baza, Procedura.OSS) == ()


def test_8_26_po_cofnieciu_pierwszego_zlozenia_okres_jest_otwarty(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 20, 10, 0, tzinfo=WARSZAWA))
    _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    pierwsze = usluga_procedury.zloz_procedure(
        k, ZlozProcedure(procedura=Procedura.OSS, okres=Okres.kwartal(2027, 1), dzien=date(2027, 4, 20), identyfikator="A1")
    )
    usluga_procedury.cofnij_zlozenie_procedury(
        k, CofnijZlozenieProcedury(zlozenie_id=pierwsze.id, powod="Pomyłka w numerze")
    )
    ponowne = usluga_procedury.zloz_procedure(
        k, ZlozProcedure(procedura=Procedura.OSS, okres=Okres.kwartal(2027, 1), dzien=date(2027, 4, 21), identyfikator="A2")
    )
    assert ponowne.id != pierwsze.id


def test_zakonczenie_procedury_oss_wpisuje_ostatni_dzien(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0, tzinfo=WARSZAWA))
    _rejestracja(k, Procedura.OSS, date(2027, 1, 1))
    usluga_procedury.zakoncz_procedure(k, ZakonczProcedure(procedura=Procedura.OSS, ostatni_dzien=date(2027, 3, 31)))
    (okno,) = baza_sme.okna(baza, Procedura.OSS)
    assert okno.do == date(2027, 3, 31)


# --- storno pozycji zestawienia IOSS (wzorzec `_wal`) -------------------------------------------


def _pozycja(conn: sqlite3.Connection, podstawa: str, podatek: str) -> int:
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO vat_ioss_pozycja (okres, kraj, stawka, waluta, podstawa_wal, podatek_wal, rodzaj_zapisu, "
            "utworzono) VALUES ('2027-01', 'DE', '19', 'EUR', ?, ?, 'pierwotny', '2027-02-01T10:00:00+01:00')",
            (podstawa, podatek),
        )
    wiersz_id = kursor.lastrowid
    assert wiersz_id is not None
    return wiersz_id


def _storno(conn: sqlite3.Connection, pierwotna: int, podstawa: str, podatek: str) -> None:
    with transakcja(conn):
        conn.execute(
            "INSERT INTO vat_ioss_pozycja (okres, kraj, stawka, waluta, podstawa_wal, podatek_wal, rodzaj_zapisu, "
            "koryguje_id, powod_korekty, utworzono) VALUES ('2027-01', 'DE', '19', 'EUR', ?, ?, 'storno', ?, "
            "'Pomyłka', '2027-02-02T10:00:00+01:00')",
            (podstawa, podatek, pierwotna),
        )


def test_storno_dodatniej_pozycji_znosi_ja_do_zera(baza: sqlite3.Connection) -> None:
    pierwotna = _pozycja(baza, "100.00", "19.00")
    _storno(baza, pierwotna, "-100.00", "-19.00")


def test_storno_ujemnej_pozycji_znosi_ja_do_zera(baza: sqlite3.Connection) -> None:
    pierwotna = _pozycja(baza, "-50.00", "-9.50")
    _storno(baza, pierwotna, "50.00", "9.50")


def test_storno_zerowej_pozycji_jest_zerem(baza: sqlite3.Connection) -> None:
    pierwotna = _pozycja(baza, "0.00", "0.00")
    _storno(baza, pierwotna, "0.00", "0.00")


def test_storno_z_inna_kwota_odmawia(baza: sqlite3.Connection) -> None:
    pierwotna = _pozycja(baza, "100.00", "19.00")
    with pytest.raises(sqlite3.IntegrityError, match="baza.storno_niezgodne"):
        _storno(baza, pierwotna, "-99.00", "-19.00")


# --- zestawienie IOSS: okres zapisu musi być miesiącem -----------------------------------------


def test_zapisz_ioss_poza_miesiacem_odmawia(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 4, 5, 10, 0, tzinfo=WARSZAWA))
    with pytest.raises(Odmowa) as blad:
        usluga_procedury.zapisz_ioss(
            k,
            ZapiszIoss(
                okres=Okres.kwartal(2027, 1),
                kraj="DE",
                stawka=Decimal("19"),
                waluta="EUR",
                podstawa=Decimal("100.00"),
                podatek=Decimal("19.00"),
            ),
        )
    assert blad.value.kod == "vat.okres_nie_deklaracji"
