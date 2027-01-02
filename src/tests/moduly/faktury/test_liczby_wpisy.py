"""Liczby faktur kontrahentów i wyszukiwanie wpisów do dokumentów na fikcyjnych fakturach.

Wartości są wpisane z opisu kroku N05-1-22 i z ręcznie policzonych kwot. Nic tu nie liczy reguł.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_odczyt
from eliczydlo.moduly.faktury.dane_odczyt import LiczbaFaktur
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu, SzukajWpisu, TrafienieWpisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from tests.moduly.faktury import fabryka_faktur as fab

MARZEC = Okres.miesiac(2026, 3)
CZERWIEC = Okres.miesiac(2026, 6)
# Nabywca i dostawca fabryki to NIP 1234563218 z krajem PL, więc identyfikator to PL i ten sam numer.
IDENTYFIKATOR = "PL1234563218"
SPRZEDAZ = CelDokumentu.FAKTURA_SPRZEDAZY
ZAKUP = CelDokumentu.FAKTURA_ZAKUPU


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = fab.nowa_baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return fab.kontekst(conn)


def _zakup(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data: date,
    identyfikator: str,
    zatwierdzony: bool = True,
    anulowany: bool = False,
) -> int:
    # Zatwierdzony zakup nie przyjmuje zmiany identyfikatora sprzedawcy, więc najpierw powstaje szkic.
    zakup_id = fab.zakup(conn, numer=numer, data_wystawienia=data, zatwierdzony=False, anulowany=anulowany)
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_identyfikator = ? WHERE id = ?", (identyfikator, zakup_id))
    if zatwierdzony:
        conn.execute("UPDATE faktura_zakupu SET zatwierdzono = ? WHERE id = ?", (fab.CHWILA, zakup_id))
    return zakup_id


def _szkic_sprzedazy(conn: sqlite3.Connection, *, nabywca: str, data: date) -> int:
    # Szkic nie ma numeru, więc data i nabywca wpisuje się do roboczego zapisu przez zwykłą zmianę.
    szkic_id = fab.szkic(conn)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_numer = ?, data_wystawienia = ? WHERE id = ?",
        (nabywca, data.isoformat(), szkic_id),
    )
    return szkic_id


def test_szkic_i_korekta_w_liczbach_okres_bierze_zatwierdzone(conn: sqlite3.Connection, k: Kontekst) -> None:
    pierwotna = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF")
    fab.faktura(
        conn,
        numer="FK/1/2026",
        data_wystawienia=date(2026, 3, 12),
        sposob="POZA_KSEF",
        seria="FK",
        rodzaj="KOR",
        koryguje_id=pierwotna,
        netto_gr=-2000,
        vat_gr=-460,
        nr=2,
    )
    _szkic_sprzedazy(conn, nabywca=fab.NIP, data=date(2026, 3, 20))

    liczby = {w.identyfikator: w for w in usluga_odczyt.liczby_faktur(k, MARZEC)}

    # Szkic tego samego kontrahenta nie wchodzi do liczby. Korekta ma własny numer i datę, więc jest fakturą.
    assert liczby == {IDENTYFIKATOR: LiczbaFaktur(IDENTYFIKATOR, sprzedaz=2, zakup=0, nabywca=True, dostawca=False)}


def test_kontrahent_tylko_ze_szkicem_ma_zera_i_nie_jest_nabywca(conn: sqlite3.Connection, k: Kontekst) -> None:
    _szkic_sprzedazy(conn, nabywca="5555555555", data=date(2026, 3, 20))

    liczby = {w.identyfikator: w for w in usluga_odczyt.liczby_faktur(k, MARZEC)}

    assert liczby == {"PL5555555555": LiczbaFaktur("PL5555555555", sprzedaz=0, zakup=0, nabywca=False, dostawca=False)}


def test_okres_bez_faktur_daje_zera_a_flagi_patrza_na_wszystkie_lata(conn: sqlite3.Connection, k: Kontekst) -> None:
    fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF")

    liczby = {w.identyfikator: w for w in usluga_odczyt.liczby_faktur(k, CZERWIEC)}

    assert liczby == {IDENTYFIKATOR: LiczbaFaktur(IDENTYFIKATOR, sprzedaz=0, zakup=0, nabywca=True, dostawca=False)}


def test_firma_kupujaca_i_sprzedajaca_ma_obie_liczby_a_szkic_i_anulowany_zakup_sie_nie_licza(
    conn: sqlite3.Connection, k: Kontekst
) -> None:
    fab.faktura(conn, numer="FV/9/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=9)
    # Identyfikator z odstępami i z przedrostkiem kraju daje ten sam kontrahent co sam numer.
    _zakup(conn, numer="ZAK/1", data=date(2026, 3, 10), identyfikator="PL 123 456 32 18")
    _zakup(conn, numer="ZAK/2", data=date(2026, 3, 11), identyfikator="1234563218", zatwierdzony=False)
    _zakup(conn, numer="ZAK/3", data=date(2026, 3, 12), identyfikator="7777777777", anulowany=True)

    liczby = {w.identyfikator: w for w in usluga_odczyt.liczby_faktur(k, MARZEC)}

    # Kontrahent z anulowanym zakupem nie ma innych faktur, więc nie wchodzi do listy.
    assert liczby == {IDENTYFIKATOR: LiczbaFaktur(IDENTYFIKATOR, sprzedaz=1, zakup=1, nabywca=True, dostawca=True)}


def test_dwiescie_kontrahentow_daje_jedno_zapytanie(conn: sqlite3.Connection, k: Kontekst) -> None:
    for numer in range(200):
        conn.execute(
            "INSERT INTO kontrahent (identyfikator, utworzono) VALUES (?, ?)",
            (f"PL{1000000000 + numer}", fab.CHWILA),
        )
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        liczby = usluga_odczyt.liczby_faktur(k, Okres.rok(2026))
    finally:
        conn.set_trace_callback(None)

    assert len(liczby) == 200
    assert all(w.sprzedaz == 0 and w.zakup == 0 for w in liczby)
    assert len(zapytania) == 1


def test_numer_rowny_wyprzedza_blizsza_kwota(conn: sqlite3.Connection, k: Kontekst) -> None:
    blizsza = fab.faktura(
        conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=1, netto_gr=100000, vat_gr=23000
    )
    rowny = fab.faktura(
        conn, numer="FV/7/2026", data_wystawienia=date(2026, 3, 6), sposob="POZA_KSEF", nr=7, netto_gr=10000, vat_gr=2300
    )

    wynik = usluga_odczyt.wpisy_do_dokumentu(
        k, SzukajWpisu(cel=SPRZEDAZ, tekst="FV/7/2026", kwota=Decimal("1230.00"), dzien=None)
    )

    assert [w.wiersz_id for w in wynik] == [rowny, blizsza]
    assert wynik[0].kwota == Decimal("123.00")


def test_bez_tekstu_blizsza_kwota_idzie_pierwsza(conn: sqlite3.Connection, k: Kontekst) -> None:
    blizsza = fab.faktura(
        conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=1, netto_gr=100000, vat_gr=23000
    )
    dalsza = fab.faktura(
        conn, numer="FV/7/2026", data_wystawienia=date(2026, 3, 6), sposob="POZA_KSEF", nr=7, netto_gr=10000, vat_gr=2300
    )

    wynik = usluga_odczyt.wpisy_do_dokumentu(
        k, SzukajWpisu(cel=SPRZEDAZ, tekst=None, kwota=Decimal("1230.00"), dzien=None)
    )

    assert [w.wiersz_id for w in wynik] == [blizsza, dalsza]


def test_dwadziescia_piec_pasujacych_daje_dwadziescia(conn: sqlite3.Connection, k: Kontekst) -> None:
    for nr in range(1, 26):
        fab.faktura(conn, numer=f"FV/{nr}/2026", data_wystawienia=date(2026, 3, 1), sposob="POZA_KSEF", nr=nr)

    wynik = usluga_odczyt.wpisy_do_dokumentu(k, SzukajWpisu(cel=SPRZEDAZ, tekst="FV/", kwota=None, dzien=None))

    assert len(wynik) == 20


def test_szkic_w_wyszukiwaniu_ma_pusty_numer_i_nie_jest_zaksiegowany(conn: sqlite3.Connection, k: Kontekst) -> None:
    szkic_id = _szkic_sprzedazy(conn, nabywca=fab.NIP, data=date(2026, 3, 20))

    wynik = usluga_odczyt.wpisy_do_dokumentu(k, SzukajWpisu(cel=SPRZEDAZ, tekst=None, kwota=None, dzien=None))

    assert wynik == (
        TrafienieWpisu(
            cel=SPRZEDAZ,
            wiersz_id=szkic_id,
            numer="",
            opis=IDENTYFIKATOR,
            dzien=date(2026, 3, 20),
            kwota=None,
            zaksiegowany=False,
        ),
    )


def test_wpis_zakupu_oddaje_numer_kwote_i_dostawce(conn: sqlite3.Connection, k: Kontekst) -> None:
    zakup_id = _zakup(conn, numer="ZAK/1", data=date(2026, 3, 10), identyfikator=fab.NIP)

    wynik = usluga_odczyt.wpisy_do_dokumentu(k, SzukajWpisu(cel=ZAKUP, tekst="ZAK/1", kwota=None, dzien=None))

    assert wynik == (
        TrafienieWpisu(
            cel=ZAKUP,
            wiersz_id=zakup_id,
            numer="ZAK/1",
            opis=IDENTYFIKATOR,
            dzien=date(2026, 3, 10),
            kwota=Decimal("123.00"),
            zaksiegowany=True,
        ),
    )


def test_wpis_dokumentu_oddaje_zatwierdzona_faktura(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/3/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=3)

    wpis = usluga_odczyt.wpis_dokumentu(k, SPRZEDAZ, faktura_id)

    assert wpis == TrafienieWpisu(
        cel=SPRZEDAZ,
        wiersz_id=faktura_id,
        numer="FV/3/2026",
        opis=IDENTYFIKATOR,
        dzien=date(2026, 3, 5),
        kwota=Decimal("123.00"),
        zaksiegowany=True,
    )


def test_wpis_dokumentu_brak_wiersza_i_odrzucona_daja_none(conn: sqlite3.Connection, k: Kontekst) -> None:
    odrzucona = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF")
    fab.proba(conn, odrzucona, nr=1, wynik="odrzucone", wyslano="2026-03-05T09:00:00.000Z")

    assert usluga_odczyt.wpis_dokumentu(k, SPRZEDAZ, odrzucona) is None
    assert usluga_odczyt.wpis_dokumentu(k, SPRZEDAZ, 999999) is None
