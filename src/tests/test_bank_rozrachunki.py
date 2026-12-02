"""Testy `bank.rozrachunki` — nieopłacone faktury z liczbą dni po
terminie oraz wpłaty bez przypisanej faktury."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import rozrachunki
from eliczydlo.core import db
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _faktura_i_korekta


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dodaj_pozycje(conn, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-05",
        kwota=Decimal("1230.00"),
        opis="",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    pozycja = bank_model.PozycjaWyciagu(**domyslne)
    raport = bank_model.importuj(conn, [pozycja])
    return raport.zaimportowane[0]


def test_faktura_bez_wplaty_jest_nieoplacona_z_dniami_po_terminie(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30), dni_platnosci=14)

    assert len(raport.nieoplacone_faktury) == 1
    f = raport.nieoplacone_faktury[0]
    assert f.numer == "FV/2026/1"
    assert f.termin_platnosci == date(2026, 9, 15)
    assert f.dni_po_terminie == 15  # 30 wrzesnia - 15 wrzesnia


def test_faktura_przed_terminem_ma_ujemna_liczbe_dni(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-25", pozycje=(("23", "1000.00", "230.00"),))

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30), dni_platnosci=14)
    f = raport.nieoplacone_faktury[0]
    assert f.dni_po_terminie < 0


def test_faktura_oplacona_znika_z_listy_po_dopasowaniu(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()


def test_faktura_robocza_nie_wchodzi_do_raportu(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", status="robocza", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()


def test_wplata_bez_faktury_wymieniona_w_raporcie(conn):
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu", data_waluty="2026-09-10")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert len(raport.wplaty_bez_faktury) == 1
    assert raport.wplaty_bez_faktury[0].kwota == Decimal("500.00")


def test_wyplaty_ujemne_nie_liczą_się_jako_wplaty_bez_faktury(conn):
    _dodaj_pozycje(conn, kwota=Decimal("-500.00"), opis="oplata")
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def test_wplata_dopasowana_znika_z_listy_wplat_bez_faktury(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def test_sformatuj_tekstowo_zawiera_kluczowe_dane(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    tekst = rozrachunki.sformatuj_tekstowo(raport)
    assert "FV/2026/1" in tekst
    assert "500.00" in tekst
    assert "2026-09-30" in tekst


def test_korekta_jest_osobna_pozycja_rozrachunkow(conn):
    """Faktura i jej korekta to dwie pozycje, każda z terminem
    `data_wystawienia + dni_platnosci`."""
    _faktura_i_korekta(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 10, 20), dni_platnosci=14)

    assert [(f.numer, f.brutto, f.termin_platnosci) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/2", Decimal("738.00"), date(2026, 10, 17)),
        ("FK/2026/1", Decimal("369.00"), date(2026, 11, 2)),
    ]


def test_wplata_za_korekte_numerem_fk_zdejmuje_tylko_korekte(conn):
    _faktura_i_korekta(conn)
    _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis="Doplata FK/2026/1", data_waluty="2026-10-20")
    raport_dop = dop.dopasuj_wszystkie(conn)
    assert len(raport_dop.dopasowane_automatycznie) == 1

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 10, 20), dni_platnosci=14)
    assert [f.numer for f in raport.nieoplacone_faktury] == ["FV/2026/2"]
    assert raport.wplaty_bez_faktury == ()
