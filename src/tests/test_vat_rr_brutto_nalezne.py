"""Brutto należne faktury VAT RR po korekcie przed zapłatą w trzech czytnikach: dopasowanie przelewu z banku,
prognoza gotówki i próg 15 000 zł.

Liczby policzone ręcznie. Faktura RR 10 t po 1000 zł netto, zwrot 7 %: netto 10 000 zł, zwrot 700 zł, brutto 10 700 zł.
Korekta przed zapłatą do 1 t po 1000 zł: netto 1 000 zł, zwrot 70 zł, brutto należne 1 070 zł. Wiersz wystawienia
w `faktura_zakupu` zostaje z 10 700 zł i nie może być czytany jako należność po korekcie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.uslugi import kontrahenci, prognoza_gotowki, vat_rr
from tests.test_vat_rr_uslugi import _kontekst, _rolnik, _wystaw, cfg, conn  # noqa: F401 (fixtury RR)

RACHUNEK_WLASNY = "PL0"


def _rachunek_wlasny_pln(conn: sqlite3.Connection) -> None:
    """Rachunek własny w kartotece z walutą PLN: bez niej bank nie dopasowuje pozycji."""
    conn.execute(
        """
        INSERT INTO rachunek_bankowy
            (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
             nazwa_banku, waluta, zrodlo, aktywny, domyslny)
        VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, 'PLN', 'recznie', 1, 0)
        """,
        (RACHUNEK_WLASNY,),
    )
    conn.commit()


def _platnosc(conn: sqlite3.Connection, *, kwota: str, opis: str) -> int:
    """Wypłata z rachunku własnego (kwota ujemna), tak jak w wyciągu. Zwraca id pozycji wyciągu."""
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny=RACHUNEK_WLASNY,
        data_waluty="2027-04-25",
        kwota=Decimal(kwota),
        opis=opis,
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    return bank_model.importuj(conn, [pozycja]).zaimportowane[0]


def _fz_wystawienia(conn: sqlite3.Connection, faktura_rr_id: int) -> int:
    return int(conn.execute("SELECT faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?", (faktura_rr_id,)).fetchone()[0])


def _korekta_przed_zaplata(cfg, conn: sqlite3.Connection, faktura_rr_id: int) -> None:
    vat_rr.skoryguj_fakture(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_rr_id=faktura_rr_id,
        data_wystawienia_korekty=date(2027, 4, 20),
        ilosc="1",
        cena="1000",
        oczywista_omylka=False,
    )


def test_przelew_brutto_nalezne_po_korekcie_przed_zaplata_dopasowuje_fakture_rr(cfg, conn):
    """Przelew 1 070 zł z tytułem z numerem RR wskazuje fakturę RR. Przed poprawką bank brał brutto z wiersza
    wystawienia (10 700 zł), więc kwota 1 070 zł nie pasowała do żadnego kandydata. Przelew 10 700 zł, czyli
    stare brutto, już nie pasuje, bo należność po korekcie to 1 070 zł."""
    _rachunek_wlasny_pln(conn)
    rr = _wystaw(cfg, conn, _rolnik(conn), ilosc="10", cena="1000").id
    fz = _fz_wystawienia(conn, rr)
    _korekta_przed_zaplata(cfg, conn, rr)

    pozycja = _platnosc(conn, kwota="-1070.00", opis="Zapłata za RR/2027/0001")
    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    assert kandydat is not None
    assert kandydat.typ == "zakup"
    assert kandydat.faktura_id == fz
    assert kandydat.numer == "RR/2027/0001"

    stary = _platnosc(conn, kwota="-10700.00", opis="Zapłata za RR/2027/0001")
    assert dop.dopasuj_pozycje(conn, stary) is None


def test_prognoza_gotowki_czyta_brutto_nalezne_po_korekcie_przed_zaplata(cfg, conn):
    """Nieopłacona faktura RR po korekcie wchodzi do prognozy z kwotą 1 070 zł, a nie z 10 700 zł z wiersza
    wystawienia. Termin z dokumentu KSeF nie istnieje dla faktury spoza KSeF, więc pozycja jest bez terminu."""
    rr = _wystaw(cfg, conn, _rolnik(conn), ilosc="10", cena="1000").id
    _korekta_przed_zaplata(cfg, conn, rr)

    zakupy = prognoza_gotowki._zakupy_prognozy(conn, date(2027, 4, 25))

    assert [(z.numer, z.brutto, z.waluta) for z in zakupy] == [("RR/2027/0001", Decimal("1070"), "PLN")]


def test_prog_15000_po_korekcie_do_brutto_nalezne_nie_do_wiersza_wystawienia(cfg, conn):
    """Ręcznie: 20 t po 1000 zł netto, zwrot 1 400 zł, brutto 21 400 zł, czyli powyżej progu 15 000 zł. Korekta
    przed zapłatą do 1 t: brutto należne 1 070 zł, poniżej progu. Wiersz wystawienia niesie 21 400 zł, więc próg
    musi czytać brutto należne."""
    rr = _wystaw(cfg, conn, _rolnik(conn), ilosc="20", cena="1000").id
    fz = _fz_wystawienia(conn, rr)
    prog = Decimal("15000")

    assert kontrahenci._przekracza_prog(conn, fz, "PLN", prog) is True

    _korekta_przed_zaplata(cfg, conn, rr)

    assert kontrahenci._przekracza_prog(conn, fz, "PLN", prog) is False
