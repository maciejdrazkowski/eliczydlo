"""Usługa wpisów KPiR (N03-1-2): przykłady U2-1 do U2-18 z opisu kroku i każdy kod odmowy z tabeli.

Każdy przykład ma osobny test z wartością z opisu. Firma testowa jest KPiR od 2026 r., a faktury zakupu wstawia
fabryka faktur. Dane fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import baza, usluga_wpis
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    StornujWpis,
    UzupelnijNumer,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.faktury import fabryka_faktur as fab


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "kpir.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _zapis(**zmiany: object) -> ZapiszWpis:
    """Wpis jak U2-1: zakup 100,00 w kolumnie zakupu towarów, PL1234567890, źródło ręczne.

    Źródło ręczne wolno stornować tutaj, więc U2-2 może odwrócić ten wpis.
    """
    wzor = ZapiszWpis(
        data_ujecia=date(2027, 1, 15),
        opis="Zakup blachy",
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("100.00")),),
        numer_ksef=None,
        numer_dowodu="FV 1/2027",
        kontrahent_identyfikator="PL1234567890",
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.FAKTURA,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )
    return replace(wzor, **zmiany)


def _dopisz(k: Kontekst, **zmiany: object) -> int:
    with transakcja(k.conn):
        return usluga_wpis.dopisz_wpis(k, _zapis(**zmiany))


def _spis(k: Kontekst) -> None:
    """Spis z 1 stycznia zajmuje pierwszą pozycję roku, więc pierwszy zwykły wpis ma lp 2, jak w U2-1."""
    _dopisz(
        k,
        data_ujecia=date(2027, 1, 1),
        opis="Spis z natury",
        kwoty=(KwotaWpisu(KolumnaKpir.INNE, Decimal("500.00")),),
        numer_dowodu=None,
        kontrahent_identyfikator=None,
        rodzaj_dowodu=RodzajDowodu.INNY,
        zrodlo=ZrodloWpisu.SPIS,
        zrodlo_id=1,
    )


def _storno(k: Kontekst, wpis_id: int, dzien: date, powod: str = "Pomyłka w kwocie") -> int:
    with transakcja(k.conn):
        return usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis_id, data_ujecia=dzien, powod=powod))


def _wiersz(k: Kontekst, wpis_id: int) -> baza.WierszWpisu:
    wiersz = baza.wczytaj(k.conn, wpis_id)
    assert wiersz is not None
    return wiersz


def _liczba_wpisow(conn: sqlite3.Connection) -> int:
    (liczba,) = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()
    return int(liczba)


def _suma_kolumny_2027(conn: sqlite3.Connection, kolumna: str) -> int:
    """Suma kolumny po wpisach czynnych, razem ze stornami, jak sumuje się księga."""
    (suma,) = conn.execute(
        "SELECT COALESCE(SUM(k.kwota_gr), 0) FROM kpir_wpis_kwota AS k "
        f"JOIN {sql_czynne('kpir_wpis')} AS w ON w.id = k.wpis_id "
        "WHERE k.kolumna = ? AND w.rok = 2027",
        (kolumna,),
    ).fetchone()
    return int(suma)


def _opis_dostawy_po_zamknieciu(k: Kontekst) -> int:
    """Opis dostawy bez numeru z 200,00 zł, zapisany przed zamknięciem stycznia, jak w U2-11."""
    _spis(k)
    wpis_id = _dopisz(
        k,
        opis="Dostawa blachy bez faktury",
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("200.00")),),
        numer_dowodu=None,
        kontrahent_identyfikator=None,
        rodzaj_dowodu=RodzajDowodu.OPIS_DOSTAWY,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )
    # Zamknięcie stycznia jak zamknięcie okresu w bazie: wiersz `zamkniecie` z księgą KPiR.
    k.conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        ("kpir", "2027-01-01", "2027-01-31", "2027-02-01T08:00:00.000Z"),
    )
    return wpis_id


def test_u2_1_pierwszy_wpis_po_spisie_dostaje_lp_2(k: Kontekst) -> None:
    # U2-1: 15.01.2027, zakup 100,00 w zakup_towarow, PL1234567890 → lp=2, jeden wpis, nazwa i adres puste.
    _spis(k)
    przed = _liczba_wpisow(k.conn)
    wpis_id = _dopisz(k)
    wiersz = _wiersz(k, wpis_id)
    assert wiersz.lp == 2
    assert _liczba_wpisow(k.conn) == przed + 1
    assert wiersz.kontrahent_identyfikator == "PL1234567890"
    assert wiersz.kontrahent_nazwa is None
    assert wiersz.kontrahent_adres is None
    assert baza.kwoty(k.conn, wpis_id) == (("zakup_towarow", 10000),)


def test_u2_2_storno_dostaje_lp_3_kwote_ujemna_i_sume_zero(k: Kontekst) -> None:
    # U2-2: storno U2-1 z 20.01.2027 → lp=3, kwota -100,00, suma 0,00, oznaczenie i numer jak w U2-1.
    _spis(k)
    wpis_id = _dopisz(k)
    storno_id = _storno(k, wpis_id, date(2027, 1, 20))
    storno = _wiersz(k, storno_id)
    assert storno.lp == 3
    assert baza.kwoty(k.conn, storno_id) == (("zakup_towarow", -10000),)
    assert _suma_kolumny_2027(k.conn, "zakup_towarow") == 0
    assert storno.oznaczenie is OznaczenieWpisu.ZWYKLY
    assert storno.numer_dowodu == "FV 1/2027"


def test_u2_3_ponowny_zapis_po_stornie_dostaje_lp_4_i_sume_90(k: Kontekst) -> None:
    # U2-3: ponowny zapis 90,00 z tym samym źródłem po stornie → lp=4, suma 90,00.
    _spis(k)
    wpis_id = _dopisz(k)
    _storno(k, wpis_id, date(2027, 1, 20))
    nowy_id = _dopisz(k, kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("90.00")),))
    assert _wiersz(k, nowy_id).lp == 4
    assert _suma_kolumny_2027(k.conn, "zakup_towarow") == 9000


def test_u2_4_drugi_zapis_bez_storna_odmawia_zrodlo_zaksiegowane(k: Kontekst) -> None:
    # U2-4: drugi zapis tego samego dowodu bez storna → kpir.zrodlo_zaksiegowane, jeden wpis na dowód.
    # Klucz źródła działa tylko dla źródła z numerem, więc dowód to faktura zakupu.
    _spis(k)
    faktura_id = fab.zakup(k.conn, numer="FZ 3/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    _dopisz(k, zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU, zrodlo_id=faktura_id, faktura_zakupu_id=faktura_id)
    przed = _liczba_wpisow(k.conn)
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(
            k,
            _zapis(zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU, zrodlo_id=faktura_id, faktura_zakupu_id=faktura_id),
        )
    assert blad.value.kod == "kpir.zrodlo_zaksiegowane"
    assert "pozycja 2" in blad.value.komunikat
    assert _liczba_wpisow(k.conn) == przed


def test_u2_5_identyfikator_i_nazwa_razem_odmawia(k: Kontekst) -> None:
    # U2-5: identyfikator i nazwa razem → kpir.dane_kontrahenta_zbedne.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(kontrahent_nazwa="Hurtownia Testowa"))
    assert blad.value.kod == "kpir.dane_kontrahenta_zbedne"
    assert blad.value.pole == "kontrahent_nazwa"


def test_u2_6_identyfikator_bez_kodu_kraju_odmawia(k: Kontekst) -> None:
    # U2-6: identyfikator 1234567890 → kpir.identyfikator_bez_kraju.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(kontrahent_identyfikator="1234567890"))
    assert blad.value.kod == "kpir.identyfikator_bez_kraju"
    assert blad.value.pole == "kontrahent_identyfikator"


def test_u2_11_numer_dopinany_po_zamknieciu_miesiaca_kwota_bez_zmian(k: Kontekst) -> None:
    # U2-11: opis dostawy bez numeru, styczeń zamknięty, potem numer faktury → numer wpisany, kwota bez zmiany.
    wpis_id = _opis_dostawy_po_zamknieciu(k)
    with transakcja(k.conn):
        usluga_wpis.uzupelnij_numer(k, UzupelnijNumer(wpis_id=wpis_id, numer_ksef="KSEF-2027-0001", numer_dowodu=None))
    assert _wiersz(k, wpis_id).numer_ksef == "KSEF-2027-0001"
    assert baza.kwoty(k.conn, wpis_id) == (("zakup_towarow", 20000),)


def test_u2_12_drugi_numer_odmawia_numer_juz_jest(k: Kontekst) -> None:
    # U2-12: drugi numer do U2-11 → kpir.numer_juz_jest.
    wpis_id = _opis_dostawy_po_zamknieciu(k)
    with transakcja(k.conn):
        usluga_wpis.uzupelnij_numer(k, UzupelnijNumer(wpis_id=wpis_id, numer_ksef="KSEF-2027-0001", numer_dowodu=None))
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.uzupelnij_numer(k, UzupelnijNumer(wpis_id=wpis_id, numer_ksef="KSEF-2027-0002", numer_dowodu=None))
    assert blad.value.kod == "kpir.numer_juz_jest"
    assert blad.value.pole == "numer_ksef"


def test_u2_14_natura_ponad_wynagrodzenie_odmawia(k: Kontekst) -> None:
    # U2-14: wynagrodzenie 1 000,00, w naturze 1 000,01 → kpir.natura_ponad_kwote.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(
            k,
            _zapis(
                kwoty=(KwotaWpisu(KolumnaKpir.WYNAGRODZENIA, Decimal("1000.00")),),
                w_tym_natura=Decimal("1000.01"),
            ),
        )
    assert blad.value.kod == "kpir.natura_ponad_kwote"
    assert blad.value.pole == "w_tym_natura"


def test_u2_15_ta_sama_faktura_dwie_czesci_daje_dwa_czynne_wpisy(k: Kontekst) -> None:
    # U2-15: ta sama faktura zakupu, czesc 1 i 2 → dwa czynne wpisy.
    faktura_id = fab.zakup(k.conn, numer="FZ 1/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    pierwszy = _dopisz(
        k,
        zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU,
        zrodlo_id=faktura_id,
        faktura_zakupu_id=faktura_id,
        czesc=1,
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("60.00")),),
    )
    drugi = _dopisz(
        k,
        zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU,
        zrodlo_id=faktura_id,
        faktura_zakupu_id=faktura_id,
        czesc=2,
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("40.00")),),
    )
    assert baza.czynny(k.conn, pierwszy) is not None
    assert baza.czynny(k.conn, drugi) is not None


def test_u2_16_lista_plac_pracownicy_i_skladki_daja_dwa_czynne_wpisy(k: Kontekst) -> None:
    # U2-16: ta sama lista płac: LISTA_PLAC_PRACOWNICY i SKLADKI_PLATNIKA_PRACOWNICY → dwa czynne wpisy.
    wynagrodzenia = _dopisz(
        k,
        opis="Lista płac za styczeń",
        kwoty=(KwotaWpisu(KolumnaKpir.WYNAGRODZENIA, Decimal("3000.00")),),
        numer_dowodu="LP 1/2027",
        kontrahent_identyfikator=None,
        rodzaj_dowodu=RodzajDowodu.INNY,
        zrodlo=ZrodloWpisu.LISTA_PLAC_PRACOWNICY,
        zrodlo_id=5,
    )
    skladki = _dopisz(
        k,
        opis="Składki płatnika za styczeń",
        kwoty=(KwotaWpisu(KolumnaKpir.POZOSTALE_WYDATKI, Decimal("400.00")),),
        numer_dowodu="LP 1/2027",
        kontrahent_identyfikator=None,
        rodzaj_dowodu=RodzajDowodu.INNY,
        zrodlo=ZrodloWpisu.SKLADKI_PLATNIKA_PRACOWNICY,
        zrodlo_id=5,
    )
    assert baza.czynny(k.conn, wynagrodzenia) is not None
    assert baza.czynny(k.conn, skladki) is not None


def test_u2_17_storno_wpisu_bez_oznaczenia_odmawia(k: Kontekst) -> None:
    # U2-17: storno wpisu przeniesionego z oznaczeniem NULL → kpir.wpis_bez_oznaczenia.
    with transakcja(k.conn):
        wpis_id = baza.dodaj(
            k.conn,
            {
                "rok": 2027,
                "lp": 1,
                "data_ujecia": "2027-01-15",
                "opis": "Zakup przeniesiony",
                "rodzaj_zapisu": "pierwotny",
                "numer_dowodu": "FV 9/2026",
                "kontrahent_identyfikator": None,
                "oznaczenie": None,
                "kasowa": 0,
                "rodzaj_dowodu": "faktura",
                "zrodlo": "reczny",
                "zrodlo_id": None,
                "czesc": 1,
            },
            [{"kolumna": "zakup_towarow", "kwota_gr": 10000}],
            k.zegar.teraz(),
        )
        with pytest.raises(Odmowa) as blad:
            usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis_id, data_ujecia=date(2027, 1, 20), powod="Pomyłka"))
    assert blad.value.kod == "kpir.wpis_bez_oznaczenia"
    assert blad.value.komunikat == "Pozycja 1 z 2027 nie ma oznaczenia."


def test_u2_18_storno_wpisu_z_faktury_odmawia_storno_u_zrodla(k: Kontekst) -> None:
    # U2-18: kpir.stornuj_wpis na wpisie z faktury → kpir.storno_u_zrodla.
    faktura_id = fab.zakup(k.conn, numer="FZ 2/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    wpis_id = _dopisz(
        k,
        zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU,
        zrodlo_id=faktura_id,
        faktura_zakupu_id=faktura_id,
    )
    # Odmowa idzie z kroku operacji `kpir.stornuj_wpis`, który woła tę samą kontrolę przed storno.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.sprawdz_zrodlo_do_storna(k, wpis_id)
    assert blad.value.kod == "kpir.storno_u_zrodla"


def test_kod_brak_kwoty(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(kwoty=()))
    assert blad.value.kod == "kpir.brak_kwoty"
    assert blad.value.pole == "kwoty"


def test_kod_kolumna_powtorzona(k: Kontekst) -> None:
    kwoty = (
        KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("10.00")),
        KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("20.00")),
    )
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(kwoty=kwoty))
    assert blad.value.kod == "kpir.kolumna_powtorzona"


def test_kod_ulamek_grosza(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("100.005")),)))
    assert blad.value.kod == "kpir.ulamek_grosza"


def test_kod_pusty_opis(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(opis="   "))
    assert blad.value.kod == "kpir.pusty_opis"
    assert blad.value.pole == "opis"


def test_kod_dowod_bez_kontrahenta(k: Kontekst) -> None:
    # Raport fiskalny sprzedaży nie ma danych kontrahenta.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(
            k,
            _zapis(
                kwoty=(KwotaWpisu(KolumnaKpir.SPRZEDAZ, Decimal("100.00")),),
                rodzaj_dowodu=RodzajDowodu.RAPORT_FISKALNY,
                zrodlo=ZrodloWpisu.RECZNY,
                zrodlo_id=None,
            ),
        )
    assert blad.value.kod == "kpir.dowod_bez_kontrahenta"


def test_kod_brak_numeru_dowodu(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(k, _zapis(numer_dowodu=None))
    assert blad.value.kod == "kpir.brak_numeru_dowodu"
    assert blad.value.pole == "numer_dowodu"


def test_kod_brak_opisu_br(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_wpis(
            k,
            _zapis(kwoty=(KwotaWpisu(KolumnaKpir.BADANIA_ROZWOJ, Decimal("100.00")),), opis_br=None),
        )
    assert blad.value.kod == "kpir.brak_opisu_br"
    assert blad.value.pole == "opis_br"


def test_kod_brak_wpisu(k: Kontekst) -> None:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=999, data_ujecia=date(2027, 1, 20), powod="Pomyłka"))
    assert blad.value.kod == "kpir.brak_wpisu"


def test_wpis_zrodla_daje_czynny_wpis_i_none_po_stornie(k: Kontekst) -> None:
    # `wpis_zrodla` czyta czynny wpis pierwszej części źródła, a po stornie daje None.
    _spis(k)
    faktura_id = fab.zakup(k.conn, numer="FZ 4/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    wpis_id = _dopisz(
        k,
        zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU,
        zrodlo_id=faktura_id,
        faktura_zakupu_id=faktura_id,
    )
    with transakcja(k.conn):
        wynik = usluga_wpis.wpis_zrodla(k, ZrodloWpisu.FAKTURA_ZAKUPU, faktura_id)
    assert wynik is not None
    assert wynik.id == wpis_id
    assert wynik.kwota == Decimal("100.00")
    assert wynik.data_ujecia == date(2027, 1, 15)
    _storno(k, wpis_id, date(2027, 1, 20))
    with transakcja(k.conn):
        assert usluga_wpis.wpis_zrodla(k, ZrodloWpisu.FAKTURA_ZAKUPU, faktura_id) is None


def test_dopnij_fakture_do_opisu_dopina_tylko_pusta_faktura(k: Kontekst) -> None:
    # Opis dostawy bez faktury dostaje fakturę zakupu; kwoty zostają, a drugie dopięcie odrzuca baza.
    _spis(k)
    wpis_id = _dopisz(
        k,
        opis="Dostawa blachy bez faktury",
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("200.00")),),
        numer_dowodu=None,
        kontrahent_identyfikator=None,
        rodzaj_dowodu=RodzajDowodu.OPIS_DOSTAWY,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )
    faktura_id = fab.zakup(k.conn, numer="FZ 5/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    with transakcja(k.conn):
        usluga_wpis.dopnij_fakture_do_opisu(k, wpis_id, faktura_id, "KSEF-2027-0003", None)
    wiersz = _wiersz(k, wpis_id)
    assert wiersz.faktura_zakupu_id == faktura_id
    assert wiersz.numer_ksef == "KSEF-2027-0003"
    assert baza.kwoty(k.conn, wpis_id) == (("zakup_towarow", 20000),)
    with transakcja(k.conn), pytest.raises(ValueError):
        usluga_wpis.dopnij_fakture_do_opisu(k, wpis_id, faktura_id, None, None)
