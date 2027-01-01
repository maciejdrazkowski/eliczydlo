"""Czynności na koncie z wiersza poleceń: stan bazy po każdej z nich, a nie tylko kod wyjścia.

Zmiana hasła, odblokowanie i reset drugiego składnika zamykają sesje konta i zostawiają ślad w dzienniku.
Dane są fikcyjne. Baza kont powstaje w katalogu tymczasowym.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.strona.logowanie import haslo, konto

TERAZ = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
NOWE_HASLO = "Nowe-fikcyjne-haslo-2027"


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _konto_id(conn: sqlite3.Connection) -> int:
    znalezione = konta.konto_po_loginie(conn, LOGIN)
    assert znalezione is not None
    return znalezione.id


def _zaloz(conn: sqlite3.Connection) -> int:
    konto.zaloz(conn, LOGIN, HASLO, teraz=TERAZ)
    return _konto_id(conn)


def _dodaj_sesje(conn: sqlite3.Connection, kid: int, skrot: str) -> None:
    konta.zapisz_sesje(
        conn,
        skrot=skrot,
        konto_id=kid,
        stan="zalogowana",
        entity_id="fikcyjna-firma",
        csrf="csrf-fikcyjny-16",
        teraz=TERAZ,
        wygasa=TERAZ + timedelta(hours=12),
    )


def _liczba(conn: sqlite3.Connection, zapytanie: str, kid: int) -> int:
    wiersz = conn.execute(zapytanie, (kid,)).fetchone()
    assert wiersz is not None
    return int(wiersz[0])


def _sesje(conn: sqlite3.Connection, kid: int) -> int:
    return _liczba(conn, "SELECT COUNT(*) FROM sesja WHERE konto_id = ?", kid)


def _skladniki(conn: sqlite3.Connection, kid: int) -> int:
    return _liczba(conn, "SELECT COUNT(*) FROM drugi_skladnik WHERE konto_id = ?", kid)


def _kody(conn: sqlite3.Connection, kid: int) -> int:
    return _liczba(conn, "SELECT COUNT(*) FROM kod_zapasowy WHERE konto_id = ?", kid)


def _linki_nieuzyte(conn: sqlite3.Connection, kid: int) -> int:
    return _liczba(conn, "SELECT COUNT(*) FROM link_rejestracji WHERE konto_id = ? AND uzyto_ts IS NULL", kid)


def _ostatni_slad(conn: sqlite3.Connection) -> str:
    wiersz = conn.execute("SELECT powod FROM dziennik_logowan WHERE etap = 'serwis' ORDER BY id DESC LIMIT 1").fetchone()
    assert wiersz is not None
    return str(wiersz[0])


def _dodaj_totp(conn: sqlite3.Connection, kid: int) -> None:
    konta.dodaj_drugi_skladnik(conn, kid, "totp", {"ostatni_krok": 0, "sekret": "fikcyjny"}, teraz=TERAZ)


def test_odblokuj_zamyka_sesje_zdejmuje_blokade_i_zostawia_slad(baza: sqlite3.Connection) -> None:
    kid = _zaloz(baza)
    konta.ustaw_blokade(baza, kid, zablokowane_do=chwila_utc(TERAZ + timedelta(hours=1)), bledy=3)
    _dodaj_sesje(baza, kid, "sesja-pierwsza")
    _dodaj_sesje(baza, kid, "sesja-druga")

    do_kiedy = konto.odblokuj(baza, LOGIN, teraz=TERAZ)

    assert do_kiedy == TERAZ + timedelta(hours=1)
    zdjeta = konta.konto_po_id(baza, kid)
    assert zdjeta is not None
    assert zdjeta.zablokowane_do is None
    assert zdjeta.bledy_drugiego == 0
    assert _sesje(baza, kid) == 0
    assert _ostatni_slad(baza) == "konto-odblokuj: usunięto sesji 2"


def test_odblokuj_konta_bez_blokady_zwraca_none_i_zamyka_sesje(baza: sqlite3.Connection) -> None:
    kid = _zaloz(baza)
    _dodaj_sesje(baza, kid, "sesja-jedyna")

    assert konto.odblokuj(baza, LOGIN, teraz=TERAZ) is None

    assert _sesje(baza, kid) == 0
    assert _ostatni_slad(baza) == "konto-odblokuj: usunięto sesji 1"


def test_zmien_haslo_zamyka_sesje_i_linki_ale_zostawia_skladniki_i_kody(baza: sqlite3.Connection) -> None:
    kid = _zaloz(baza)
    _dodaj_totp(baza, kid)
    konta.zapisz_kody_zapasowe(baza, kid, ("skrot-kodu-fikcyjnego",))
    _dodaj_sesje(baza, kid, "sesja-pierwsza")
    _dodaj_sesje(baza, kid, "sesja-druga")
    assert _linki_nieuzyte(baza, kid) == 1

    usuniete = konto.zmien_haslo(baza, LOGIN, NOWE_HASLO, teraz=TERAZ)

    assert usuniete == 2
    assert _sesje(baza, kid) == 0
    assert _linki_nieuzyte(baza, kid) == 0
    assert _skladniki(baza, kid) == 1
    assert _kody(baza, kid) == 1
    zmienione = konta.konto_po_id(baza, kid)
    assert zmienione is not None
    assert haslo.zgodne(zmienione.haslo_hash, NOWE_HASLO)
    assert not haslo.zgodne(zmienione.haslo_hash, HASLO)
    assert _ostatni_slad(baza) == "konto-zmien-haslo: usunięto sesji 2"


def test_resetuj_2fa_usuwa_skladniki_kody_linki_i_sesje_zdejmuje_blokade_i_wydaje_link(
    baza: sqlite3.Connection,
) -> None:
    kid = _zaloz(baza)
    _dodaj_totp(baza, kid)
    konta.zapisz_kody_zapasowe(baza, kid, ("skrot-kodu-fikcyjnego",))
    konta.ustaw_blokade(baza, kid, zablokowane_do=chwila_utc(TERAZ + timedelta(hours=1)), bledy=3)
    _dodaj_sesje(baza, kid, "sesja-jedyna")

    wynik = konto.resetuj_2fa(baza, LOGIN, teraz=TERAZ)

    assert wynik.usuniete_skladniki == 1
    assert _skladniki(baza, kid) == 0
    assert _kody(baza, kid) == 0
    assert _sesje(baza, kid) == 0
    zresetowane = konta.konto_po_id(baza, kid)
    assert zresetowane is not None
    assert zresetowane.zablokowane_do is None
    # Po resecie zostaje tylko nowy link, a stary z zakładania zniknął
    assert _linki_nieuzyte(baza, kid) == 1
    assert konta.zuzyj_link_rejestracji(baza, konto.skrot_linku(wynik.link.token), kid, teraz=TERAZ) is True
    assert _ostatni_slad(baza) == "konto-resetuj-2fa: usunięto składników 1"
