"""Zasilenie rejestru sprzedaży dla WDT w walucie obcej (art. 20 ust. 1 ustawy o VAT).

Obowiązek WDT powstaje z chwilą wystawienia faktury, najpóźniej 15. dnia miesiąca po
miesiącu dostawy. Okres w JPK_V7M to miesiąc tego obowiązku, a nie miesiąc dostawy.
Liczby policzone ręcznie: 1000 EUR × 4,2500 = 4250,00 zł (K_21).
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie as rv_nabycie


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura_wdt_eur(
    conn: sqlite3.Connection,
    *,
    data_sprzedazy: str,
    data_wystawienia: str,
    kurs_nbp: str = "4.2500",
    nr_w_roku: int = 9,
) -> int:
    """Faktura WDT w EUR z nagłówkiem zagranicznym (migracja 0065): nabywca z numerem
    VAT UE, kurs VAT zapisany na nagłówku tak, jak robi to `faktury.wystaw`."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            waluta, kurs_nbp, nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            ?, 2026, ?, ?, ?,
            '1122003017', 'DE123456789', 'Muster GmbH', 'Hauptstr. 1, Berlin',
            'vat', '1000.00', '0.00', '1000.00', 'przyjeta', NULL, 'FV',
            'EUR', ?, 'DE', 'vat_ue'
        )
        """,
        (f"FV/2026/{nr_w_roku}", nr_w_roku, data_wystawienia, data_sprzedazy, kurs_nbp),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Dostawa towaru', '1', 'szt', '1000.00', '1000.00',
                  '0 WDT', '0.00', '1000.00')
        """,
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _wiersz(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()


def test_wdt_dostawa_koncem_pazdziernika_faktura_w_listopadzie_idzie_do_listopada(conn):
    # Dostawa 29.10.2026 (czwartek), faktura 04.11.2026 (środa). Obowiązek 04.11, okres 2026-11.
    # Kod sprzed poprawki wpisywał 2026-10 (miesiąc dostawy).
    faktura_id = _faktura_wdt_eur(conn, data_sprzedazy="2026-10-29", data_wystawienia="2026-11-04")

    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersz = _wiersz(conn, faktura_id)
    assert wiersz["okres"] == "2026-11"
    assert Decimal(wiersz["k_21"]) == Decimal("4250.00")


def test_wdt_faktura_po_15_dniu_nastepnego_miesiaca_liczy_sie_od_15_dnia(conn):
    # Dostawa 29.10.2026, faktura 20.12.2026 (po 15.11). Obowiązek to min(20.12, 15.11) = 15.11,
    # okres 2026-11. Sama data wystawienia (grudzień) dawałaby 2026-12, więc test
    # rozróżnia regułę art. 20 ust. 1 od zwykłego okresu z wystawienia.
    faktura_id = _faktura_wdt_eur(conn, data_sprzedazy="2026-10-29", data_wystawienia="2026-12-20")

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _wiersz(conn, faktura_id)["okres"] == "2026-11"


def test_wdt_grudzien_do_stycznia_15_dnia(conn):
    # Dostawa 20.12.2026, faktura 05.01.2027: obowiązek 05.01, okres 2027-01.
    # Przełom roku: 15. dzień następnego miesiąca to 15.01.2027, faktura jest wcześniej.
    faktura_id = _faktura_wdt_eur(conn, data_sprzedazy="2026-12-20", data_wystawienia="2027-01-05")

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _wiersz(conn, faktura_id)["okres"] == "2027-01"


def _korekta_wdt(conn: sqlite3.Connection, *, korygowana: int) -> int:
    """Korekta typu 1 (seria FK) dostawy WDT z 1000 do 600 EUR: para wierszy przed (`stan_przed` = 1) i po,
    tak jak zapisuje ją `faktury/korekta.py`. Zasilenie liczy różnicę, czyli minus 400 EUR."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            waluta, kurs_nbp, nabywca_kod_kraju, nabywca_rodzaj_id,
            koryguje_fakture_id, typ_korekty
        ) VALUES (
            'FK/2026/1', 2026, 1, '2026-11-04', '2026-10-29',
            '1122003017', 'DE123456789', 'Muster GmbH', 'Hauptstr. 1, Berlin',
            'vat', '600.00', '0.00', '600.00', 'przyjeta', NULL, 'FK',
            'EUR', '4.2500', 'DE', 'vat_ue', ?, 1
        )
        """,
        (korygowana,),
    )
    korekta_id = db.wymagany_lastrowid(cur)
    for lp, (netto, stan_przed) in enumerate((("1000.00", 1), ("600.00", 0)), start=1):
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, stan_przed
            ) VALUES (?, ?, 'Dostawa towaru', '1', 'szt', ?, ?, '0 WDT', '0.00', ?, ?)
            """,
            (korekta_id, lp, netto, netto, netto, stan_przed),
        )
    conn.commit()
    return korekta_id


def _zbuduj_lancuchy_wdt(conn: sqlite3.Connection, ile: int) -> None:
    """`ile` dostaw WDT, każda w osobnym łańcuchu. Pierwsza ma korektę, więc jej łańcuch ma dwa ogniwa."""
    for nr in range(1, ile + 1):
        faktura_id = _faktura_wdt_eur(
            conn, data_sprzedazy="2026-10-29", data_wystawienia="2026-11-04", nr_w_roku=nr
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
        if nr == 1:
            rv.zasilanie_sprzedaz(conn, _korekta_wdt(conn, korygowana=faktura_id))


def _zapytania_lancuchow(conn: sqlite3.Connection, ile: int) -> tuple[int, tuple[rv_nabycie._Lancuch, ...]]:
    """Liczba zapytań SQL, jakie zużyńczenie `_lancuchy` wykonuje przy `ile` dostawach, i jego wynik."""
    _zbuduj_lancuchy_wdt(conn, ile)
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        lancuchy = rv_nabycie._lancuchy(conn)
    finally:
        conn.set_trace_callback(None)
    return len(zapytania), lancuchy


def test_lancuchy_wdt_liczba_zapytan_nie_rosnie_z_liczba_lancuchow(tmp_path):
    # Dwie dostawy (jedna z korektą) i dwadzieścia dostaw (też jedna z korektą) dają po tyle samo zapytań SQL.
    # Kod sprzed poprawki pyta o wiersze każdego członka i o korzeń i dowody każdego łańcucha, więc liczba zapytań
    # rośnie o kilka na łańcuch. Każda liczba faktur ma własną bazę, bo numery faktur muszą być unikalne w roku.
    polaczenie_2 = db.polacz(tmp_path / "dwa.db")
    db.migruj(polaczenie_2)
    polaczenie_20 = db.polacz(tmp_path / "dwadziescia.db")
    db.migruj(polaczenie_20)
    try:
        zapytania_2, lancuchy_2 = _zapytania_lancuchow(polaczenie_2, 2)
        zapytania_20, lancuchy_20 = _zapytania_lancuchow(polaczenie_20, 20)
    finally:
        polaczenie_2.close()
        polaczenie_20.close()

    assert [len(lancuch.ogniwa) for lancuch in lancuchy_2] == [2, 1]
    assert len(lancuchy_20) == 20
    assert [len(lancuch.ogniwa) for lancuch in lancuchy_20] == [2] + [1] * 19
    assert zapytania_2 == zapytania_20
