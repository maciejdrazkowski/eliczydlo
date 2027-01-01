"""Sesje, linki i blokada konta w `web.db`: zmiana hasła, reset drugiego składnika, wygasanie sesji,
zawieszona próba, dławienie logowań i zapis wpisu dziennika. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LIMIT = 5
CSRF = "c" * 16
ADRES = "adres-fikcyjny"
PARAMETRY_PROBY = {
    "limit": LIMIT,
    "czas_blokady": timedelta(minutes=15),
    "zawieszona_po": timedelta(seconds=60),
}


def _ile(conn: sqlite3.Connection, tabela: str, konto_id: int) -> int:
    wynik = conn.execute(f"SELECT count(*) FROM {tabela} WHERE konto_id = ?", (konto_id,)).fetchone()
    return int(wynik[0])


def _sesja(conn: sqlite3.Connection, skrot: str, konto_id: int, *, wygasa: timedelta = timedelta(hours=1)) -> None:
    konta.zapisz_sesje(
        conn,
        skrot=skrot,
        konto_id=konto_id,
        stan="zalogowana",
        entity_id="firma-fikcyjna",
        csrf=CSRF,
        teraz=T0,
        wygasa=T0 + wygasa,
    )


def _dwa_konta(conn: sqlite3.Connection) -> tuple[int, int]:
    konto_a = konta.zaloz_konto(conn, "jan.fikcyjny", "skrot-a", teraz=T0)
    konto_b = konta.zaloz_konto(conn, "ewa.fikcyjna", "skrot-b", teraz=T0)
    return konto_a, konto_b


def test_zmiana_hasla_usuwa_sesje_i_niezuzyte_linki_tylko_tego_konta(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_a, konto_b = _dwa_konta(conn)
        _sesja(conn, "sesja-a-1", konto_a)
        _sesja(conn, "sesja-a-2", konto_a)
        _sesja(conn, "sesja-b-1", konto_b)
        konta.zapisz_link_rejestracji(conn, konto_a, "link-niezuzyty", wygasa=T0 + timedelta(days=1))
        konta.zapisz_link_rejestracji(conn, konto_a, "link-zuzyty", wygasa=T0 + timedelta(days=1))
        assert konta.zuzyj_link_rejestracji(conn, "link-zuzyty", konto_a, teraz=T0)
        konta.dodaj_drugi_skladnik(conn, konto_a, "totp", {"sekret": "fikcyjny"}, teraz=T0)

        usuniete = konta.zmien_haslo(conn, konto_a, "nowy-skrot")

        assert usuniete == 2
        konto = konta.konto_po_id(conn, konto_a)
        assert konto is not None and konto.haslo_hash == "nowy-skrot"
        assert konta.sesja_po_skrocie(conn, "sesja-a-1") is None
        assert konta.sesja_po_skrocie(conn, "sesja-a-2") is None
        assert konta.sesja_po_skrocie(conn, "sesja-b-1") is not None
        assert not konta.link_rejestracji_wazny(conn, "link-niezuzyty", teraz=T0)
        # Zużyty link zostaje w bazie jako ślad użycia, a składniki drugiego kroku nie znikają.
        assert _ile(conn, "link_rejestracji", konto_a) == 1
        assert len(konta.drugie_skladniki(conn, konto_a)) == 1


def test_reset_drugiego_skladnika_usuwa_skladniki_kody_linki_i_sesje_tylko_tego_konta(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_a, konto_b = _dwa_konta(conn)
        konta.dodaj_drugi_skladnik(conn, konto_a, "totp", {"sekret": "fikcyjny-a"}, teraz=T0)
        konta.dodaj_drugi_skladnik(conn, konto_b, "totp", {"sekret": "fikcyjny-b"}, teraz=T0)
        konta.zapisz_kody_zapasowe(conn, konto_a, ("kod-a-1", "kod-a-2"))
        konta.zapisz_link_rejestracji(conn, konto_a, "link-a", wygasa=T0 + timedelta(days=1))
        _sesja(conn, "sesja-a", konto_a)
        _sesja(conn, "sesja-b", konto_b)

        usuniete = konta.usun_drugie_skladniki(conn, konto_a)

        assert usuniete == 1
        assert konta.drugie_skladniki(conn, konto_a) == ()
        assert _ile(conn, "kod_zapasowy", konto_a) == 0
        assert _ile(conn, "link_rejestracji", konto_a) == 0
        assert _ile(conn, "sesja", konto_a) == 0
        assert konta.konto_po_id(conn, konto_a) is not None
        assert len(konta.drugie_skladniki(conn, konto_b)) == 1
        assert konta.sesja_po_skrocie(conn, "sesja-b") is not None


def test_usun_wygasle_sesje_zostawia_zywe(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_a, _ = _dwa_konta(conn)
        _sesja(conn, "stara", konto_a, wygasa=-timedelta(minutes=1))
        _sesja(conn, "na-granicy", konto_a, wygasa=timedelta(0))
        _sesja(conn, "zywa", konto_a, wygasa=timedelta(hours=1))

        usuniete = konta.usun_wygasle_sesje(conn, teraz=T0)

        assert usuniete == 2
        assert konta.sesja_po_skrocie(conn, "stara") is None
        assert konta.sesja_po_skrocie(conn, "na-granicy") is None
        assert konta.sesja_po_skrocie(conn, "zywa") is not None


def test_zawieszona_proba_blokuje_po_uplywie_okna_i_kasuje_sesje(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_id = konta.zaloz_konto(conn, "jan.fikcyjny", "skrot", teraz=T0)
        for numer in range(1, LIMIT + 1):
            assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=T0, **PARAMETRY_PROBY) == numer
        _sesja(conn, "sesja", konto_id)

        # Próba sprzed mniej niż `zawieszona_po` jeszcze trwa, więc konto nie jest blokowane.
        teraz_krotko = T0 + timedelta(seconds=30)
        assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=teraz_krotko, **PARAMETRY_PROBY) is None
        konto = konta.konto_po_id(conn, konto_id)
        assert konto is not None and konto.zablokowane_do is None and konto.bledy_drugiego == LIMIT
        assert konta.sesja_po_skrocie(conn, "sesja") is not None

        # Po oknie zawieszona próba staje się zwykłą blokadą: licznik od zera i sesje usunięte.
        teraz = T0 + timedelta(seconds=61)
        assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=teraz, **PARAMETRY_PROBY) is None
        konto = konta.konto_po_id(conn, konto_id)
        assert konto is not None
        assert konto.zablokowane_do == chwila_utc(teraz + timedelta(minutes=15))
        assert konto.bledy_drugiego == 0
        assert konta.sesja_po_skrocie(conn, "sesja") is None

        # W trakcie blokady próba nie wchodzi, a po jej końcu licznik zaczyna od jedynki.
        w_blokadzie = teraz + timedelta(seconds=1)
        assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=w_blokadzie, **PARAMETRY_PROBY) is None
        koniec = teraz + timedelta(minutes=15)
        assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=koniec, **PARAMETRY_PROBY) == 1


def test_dlawione_zadania_zwijaja_sie_do_jednego_wpisu(tmp_path: Path) -> None:
    dlawiony_do = T0 + timedelta(minutes=10)
    with konta.otwarta(tmp_path / "web.db") as conn:

        def proba(przesuniecie: timedelta) -> tuple[int, datetime | None]:
            return konta.zarezerwuj_probe_hasla(
                conn,
                teraz=T0 + przesuniecie,
                okno_od=T0 + przesuniecie - timedelta(hours=1),
                login="jan.fikcyjny",
                adres=ADRES,
                klucz_adresu=ADRES,
                etap="haslo",
                dlawiony_do=lambda _bledy: dlawiony_do,
            )

        pierwszy, do_pierwszego = proba(timedelta(0))
        drugi, _ = proba(timedelta(seconds=5))
        trzeci, _ = proba(timedelta(seconds=10))

        assert pierwszy == drugi == trzeci
        assert do_pierwszego == dlawiony_do
        wiersze = conn.execute(
            "SELECT id, powod, powtorzen FROM dziennik_logowan WHERE klucz_adresu = ?", (ADRES,)
        ).fetchall()
        assert wiersze == [(pierwszy, "dlawienie", 2)]

        # Po minucie od pierwszego wpisu dławienie tworzy nowy wpis, a stary zostaje z licznikiem.
        czwarty, _ = proba(timedelta(minutes=2))
        assert czwarty != pierwszy
        wiersze = conn.execute(
            "SELECT id, powtorzen FROM dziennik_logowan WHERE klucz_adresu = ? ORDER BY id", (ADRES,)
        ).fetchall()
        assert wiersze == [(pierwszy, 2), (czwarty, 0)]


class _BezIdentyfikatora:
    """Połączenie, którego zapis nie zwraca numeru wiersza, jak przy błędzie sterownika."""

    lastrowid = None

    def execute(self, *_argumenty: object) -> _BezIdentyfikatora:
        return self


def test_zapis_wpisu_logowania_bez_identyfikatora_to_blad() -> None:
    polaczenie = cast(sqlite3.Connection, _BezIdentyfikatora())

    with pytest.raises(ValueError, match="identyfikatora wpisu logowania"):
        konta.zapisz_logowanie(
            polaczenie,
            teraz=T0,
            login="jan.fikcyjny",
            adres=ADRES,
            klucz_adresu=ADRES,
            etap="haslo",
            wynik="odmowa",
            powod=konta.PROBA_HASLA,
        )
