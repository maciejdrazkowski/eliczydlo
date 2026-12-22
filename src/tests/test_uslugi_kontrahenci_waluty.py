"""Waluty i zbiór faktur w przeglądzie kontrahentów (`uslugi.kontrahenci`, `kontrahenci.bialalista`).

Dane fikcyjne. Kwoty liczone ręcznie:
- faktura w EUR na 10 000,00 EUR zapłacona z rachunku w PLN przelewem 12 000,00 zł: program nie zna kwoty w EUR
  (brak wiersza różnicy kursowej), więc nie wie, czy faktura jest zapłacona, i nie uznaje jej za zapłaconą;
- faktura w PLN 20 000,00 zł zapłacona dwoma przelewami z rachunku w PLN 12 000,00 zł i 8 000,00 zł: razem 20 000,00 zł;
- zapłata z rachunku w EUR przy progu 15 000 zł: koszt w złotych nieznany, więc komunikat nie podaje kwoty
  do zmniejszenia kosztów;
- faktura od dostawcy z zagranicznym numerem VAT (`DE123456789`) nie podlega sprawdzeniu rachunku w białej liście,
  więc nie liczy się w kaflu „niesprawdzone".
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.kontrahenci.bialalista import Platnosc, komunikat_kosztu
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK_PLN = "PL61109010140000071219812874"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    polaczenie.execute(
        """
        INSERT INTO rachunek_bankowy
            (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
             nazwa_banku, waluta, zrodlo, aktywny, domyslny)
        VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, 'PLN', 'recznie', 1, 0)
        """,
        (_RACHUNEK_PLN,),
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _faktura_zakupu(conn: sqlite3.Connection, *, numer: str, brutto: str, waluta: str, nip: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-05',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', ?, ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, nip, NIP_TESTOWY, waluta, brutto, brutto),
    )
    conn.commit()
    return int(cur.lastrowid)


def _pozycja_wyciagu(conn: sqlite3.Connection, *, faktura_id: int, kwota: str, hash_: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji, faktura_zakupu_id)
        VALUES (?, '2026-08-10', ?, 'przelew', 'wyciag-fikcyjny.csv', 'csv', ?, ?)
        """,
        (_RACHUNEK_PLN, kwota, hash_, faktura_id),
    )
    conn.commit()


def test_zaplata_z_rachunku_pln_za_fakture_eur_bez_roznicy_nie_wchodzi_do_sumy(conn):
    """Bez kwoty w EUR program nie wie, ile z faktury zapłacono: to odmowa sumy, nie zgadnięta kwota."""
    fid = _faktura_zakupu(conn, numer="FZ/EUR/1", brutto="10000.00", waluta="EUR", nip=_NIP_DOSTAWCY)
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-eur-1")

    with pytest.raises(BankError) as blad:
        uslugi_kontrahenci._zaplacono(conn, fid)

    assert blad.value.kod == "kontrahent.zaplata_bez_kwoty_w_walucie"


def test_zaplaty_w_zlotych_za_fakture_pln_sumuja_sie_w_zlotych(conn):
    """Dwie zapłaty z rachunku w PLN za fakturę w PLN: 12 000,00 zł + 8 000,00 zł = 20 000,00 zł."""
    fid = _faktura_zakupu(conn, numer="FZ/PLN/1", brutto="20000.00", waluta="PLN", nip=_NIP_DOSTAWCY)
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-pln-1")
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-8000.00", hash_="h-pln-2")

    assert uslugi_kontrahenci._zaplacono(conn, fid) == Decimal("20000.00")


def test_zaplata_z_rachunku_w_walucie_obcej_nie_dostaje_kwoty_w_zlotych_bez_kursu():
    """Przy progu 15 000 zł zapłata 5 000 EUR bez kwoty w złotych (`kwota=None`) nie wlicza się do kosztu:
    komunikat mówi, że koszt jest nieustalony, i nie podaje kwoty do zmniejszenia kosztów."""
    wynik = komunikat_kosztu(
        brutto=Decimal("21000.00"),
        data_wystawienia=date(2026, 8, 5),
        platnosci=[
            Platnosc(
                data=date(2026, 8, 10),
                kwota=None,
                dostawca_czynny=True,
                powod_nieustalenia="rachunek w walucie EUR bez kursu.",
            )
        ],
    )

    assert wynik.wylaczenia == ()
    assert wynik.nieustalone == ()
    assert "Nie ustalono kosztu zapłaty z 2026-08-10: rachunek w walucie EUR bez kursu." in wynik.tekst
    assert "Zmniejsz koszty" not in wynik.tekst
    assert "Koszt nie wymaga korekty" not in wynik.tekst


def test_czesciowa_zaplata_w_zlotych_za_fakture_eur_nie_oznacza_zaplaty(conn):
    """Faktura 10 000 EUR (bez kursu VAT, wiec zostaje na liscie), zaplacona 12 000 zl z rachunku PLN.
    Stary kod porownywal 12 000 z 10 000 i uznawal fakture za zaplacona. Teraz program nie zna kwoty w EUR:
    faktura nie jest zaplacona, nie dostaje tytulu przelewu ani komunikatu MPP, a lista mowi, czego nie ustalono."""
    fid = _faktura_zakupu(conn, numer="FZ/EUR/2", brutto="10000.00", waluta="EUR", nip="1111111111")
    conn.execute("UPDATE faktura_zakupu SET nr_ksef = 'KSEF-FZ/EUR/2', zrodlo = 'ksef' WHERE id = ?", (fid,))
    conn.commit()
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-eur-2")

    pozycja = next(
        p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 8, 20)) if p.faktura.faktura_zakupu_id == fid
    )

    assert pozycja.zaplacona is False
    assert pozycja.tytul_przelewu is None
    assert pozycja.nieustalona is not None
    assert "Nie ustalono" in (pozycja.komunikat_mpp or "")
    assert pozycja.tekst_tytulu == "nie ustalono zapłaty: tytuł przelewu nie jest podany"


def test_liczniki_pomijaja_zagranicznego_dostawce_bez_polskiego_nip(conn):
    """Zagraniczny numer VAT (kod kraju, nie dziesięć cyfr) nie jest sprawdzany w wykazie, więc nie ma go w kaflu."""
    fid = _faktura_zakupu(conn, numer="FZ/DE/1", brutto="20000.00", waluta="PLN", nip=_NIP_DOSTAWCY)
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = 'DE123456789' WHERE id = ?", (fid,))
    conn.commit()

    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 0)
    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []
