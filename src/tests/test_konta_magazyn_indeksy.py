"""`web.db`, schemat 3: indeksy częściowe dławienia, zwijanie wpisów `dlawienie`.

Zapytania dławienia
chodzą w `BEGIN IMMEDIATE` i skanowały cały dziennik klucza adresu — blokada
zapisu trwała 1,7 ms przy pustym dzienniku, 90 ms przy 100 tys. wierszy i
364 ms przy 400 tys., więc 40 równoległych żądań przekraczało
`busy_timeout` (5 s) i dawało `database is locked` na logowaniu właściciela.

MUTACJA-DOWOD: w `magazyn._WARUNEK_SUKCESU_ADRESU`
literał `'drugi_skladnik'` zamieniony na `?` → czerwony
`test_zapytania_dlawienia_ida_po_indeksach_czesciowych[sukces]`
; to samo
w `_WARUNEK_BLEDOW_HASLA` (`'odmowa'` → `?`) → czerwone `[bledy_hasla]`;
po cofnięciu zielone. Zapytanie z dławienia wpisów (`'dlawienie'` → `?`)
czerwieni `[dlawienie]`.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.konta import magazyn

T0 = datetime(2026, 10, 1, 10, 0, 0, tzinfo=UTC)


@pytest.fixture
def web(tmp_path: Path):
    conn = magazyn.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _wpis(conn, chwila, klucz, etap, wynik, powod):
    magazyn.zapisz_logowanie(
        conn, teraz=chwila, login="x", adres=klucz, klucz_adresu=klucz, etap=etap, wynik=wynik, powod=powod
    )


def _plan(conn, sql: str) -> str:
    """Plan zapytania z KAŻDYM `?` związanym (planista nie widzi wartości
    poza literałami — tak samo jak przy prawdziwych parametrach)."""
    parametry = ["k"] * sql.count("?")
    return " | ".join(w[3] for w in conn.execute("EXPLAIN QUERY PLAN " + sql, parametry))


# --- migracja 2 -> 3 -----------------------------------------------------------


def test_migracja_schematu_2_do_3_zachowuje_dane_i_zaklada_indeksy(tmp_path):
    """`web.db` sprzed poprawek (schemat 2) dociąga się do 3 bez
    utraty konta, licznika i dziennika."""
    sciezka = tmp_path / "web.db"
    surowe = sqlite3.connect(sciezka, isolation_level=None)
    for numer in (1, 2):
        for instrukcja in magazyn._MIGRACJE[numer].split(";"):
            if instrukcja.strip():
                surowe.execute(instrukcja)
    surowe.execute("PRAGMA user_version = 2")
    surowe.execute("INSERT INTO konto (login, haslo_hash, bledy_drugiego) VALUES ('w', 'h', 4)")
    surowe.execute(
        "INSERT INTO dziennik_logowan (login, adres, klucz_adresu, etap, wynik, powod) "
        "VALUES ('w', '198.51.100.1', '198.51.100.1', 'haslo', 'odmowa', 'zle_haslo')"
    )
    surowe.close()
    conn = magazyn.otworz(sciezka)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3 == magazyn.WERSJA_SCHEMATU
        konto = magazyn.konto_po_loginie(conn, "w")
        assert konto is not None and konto.bledy_drugiego == 4
        assert conn.execute("SELECT proba_ts FROM konto").fetchone() == (None,)
        assert [(w.klucz_adresu, w.powod) for w in magazyn.dziennik_logowan(conn)] == [
            ("198.51.100.1", "zle_haslo")
        ]
        assert conn.execute("SELECT powtorzen FROM dziennik_logowan").fetchone() == (0,)
        indeksy = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert {"dziennik_bledy_hasla", "dziennik_sukces_adresu", "dziennik_dlawienie"} <= indeksy
    finally:
        conn.close()


# --- indeksy częściowe ---------------------------------------------------------


def test_warunki_zapytan_to_dokladnie_warunki_indeksow(web):
    """Stałe warunków (z literałami) siedzą w definicjach indeksów z
    migracji; `PROBA_HASLA` jest jednym z literałów."""
    definicje = {
        nazwa: sql
        for nazwa, sql in web.execute("SELECT name, sql FROM sqlite_master WHERE type='index'")
    }
    assert magazyn._WARUNEK_BLEDOW_HASLA in definicje["dziennik_bledy_hasla"]
    assert magazyn._WARUNEK_SUKCESU_ADRESU in definicje["dziennik_sukces_adresu"]
    assert "powod = 'dlawienie'" in definicje["dziennik_dlawienie"]
    assert "powod = 'dlawienie'" in magazyn._SQL_DLAWIENIE_WPIS
    assert magazyn.PROBA_HASLA == "proba_hasla"
    assert "?" not in magazyn._WARUNEK_BLEDOW_HASLA + magazyn._WARUNEK_SUKCESU_ADRESU


@pytest.mark.parametrize(
    ("sql", "indeks"),
    [
        (magazyn._SQL_SUKCES_ADRESU, "dziennik_sukces_adresu"),
        (magazyn._SQL_BLEDY_HASLA, "dziennik_bledy_hasla"),
        (magazyn._SQL_DLAWIENIE_WPIS, "dziennik_dlawienie"),
    ],
    ids=["sukces", "bledy_hasla", "dlawienie"],
)
def test_zapytania_dlawienia_ida_po_indeksach_czesciowych(web, sql, indeks):
    """Plan z danymi mieszanymi (dużo wierszy innych rodzajów) schodzi po
    indeksie częściowym, nie po ogólnym `dziennik_logowan_adres`."""
    rng = random.Random(1)
    wiersze = [
        (
            magazyn.ts(T0 + timedelta(seconds=i)),
            "x",
            "a",
            rng.choice(["k1", "k2"]),
            rng.choice(["haslo", "drugi_skladnik", "rejestracja"]),
            rng.choice(["odmowa", "sukces", "blokada"]),
            rng.choice(["zle_haslo", "dlawienie", "proba_hasla", "totp"]),
        )
        for i in range(5000)
    ]
    web.execute("BEGIN")
    web.executemany(
        "INSERT INTO dziennik_logowan (ts, login, adres, klucz_adresu, etap, wynik, powod) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        wiersze,
    )
    web.execute("COMMIT")
    plan = _plan(web, sql)
    assert f"USING INDEX {indeks}" in plan or f"USING COVERING INDEX {indeks}" in plan, plan
    assert "SCAN" not in plan, plan


# --- te same wyniki co przed zawężeniem -----------------------------------------


def _bledne_hasla_dawniej(conn, klucz_adresu: str, od: datetime) -> list[datetime]:
    """`bledne_hasla_adresu` sprzed schematu 3 (zapytania bez dolnej granicy
    i z `?` w miejscu stałej): wzorzec semantyki."""
    od_ts = magazyn.ts(od)
    sukces = conn.execute(
        "SELECT max(ts) FROM dziennik_logowan WHERE klucz_adresu = ? AND wynik = 'sukces' "
        "AND etap = 'drugi_skladnik'",
        (klucz_adresu,),
    ).fetchone()[0]
    if sukces is not None and sukces > od_ts:
        od_ts = sukces
    return [
        magazyn.z_ts(w[0])
        for w in conn.execute(
            "SELECT ts FROM dziennik_logowan WHERE klucz_adresu = ? "
            "AND etap IN ('haslo', 'rejestracja') "
            "AND wynik = 'odmowa' AND powod IN ('zle_haslo', ?) AND ts > ? ORDER BY ts",
            (klucz_adresu, magazyn.PROBA_HASLA, od_ts),
        )
    ]


def test_zawezone_zapytania_daja_te_same_wyniki_co_dawne(web):
    """Różnicowo na losowym dzienniku: sukcesy przed oknem, w oknie i po
    ostatnich błędach, różne etapy, powody i klucze."""
    rng = random.Random(7)
    web.execute("BEGIN")
    for i in range(3000):
        _wpis(
            web,
            T0 + timedelta(minutes=i),
            rng.choice(["k1", "k2", "k3"]),
            rng.choice(["haslo", "haslo", "rejestracja", "drugi_skladnik"]),
            rng.choice(["odmowa", "odmowa", "sukces", "blokada"]),
            rng.choice(["zle_haslo", "proba_hasla", "dlawienie", "haslo_poprawne", "totp"]),
        )
    web.execute("COMMIT")
    for od in (T0, T0 + timedelta(hours=7), T0 + timedelta(hours=30), T0 + timedelta(days=3)):
        for klucz in ("k1", "k2", "k3", "brak"):
            assert magazyn.bledne_hasla_adresu(web, klucz, od) == _bledne_hasla_dawniej(web, klucz, od)


# --- zwijanie wpisów dławienia ---------------------------------------------------


def _zarezerwuj(web, chwila, *, dlawiony: bool):
    return magazyn.zarezerwuj_probe_hasla(
        web,
        teraz=chwila,
        okno_od=chwila - timedelta(hours=24),
        login="w",
        adres="198.51.100.9",
        klucz_adresu="198.51.100.9",
        etap="haslo",
        dlawiony_do=lambda _bledy: chwila + timedelta(minutes=1) if dlawiony else None,
    )


def _dlawienia(web):
    return web.execute(
        "SELECT ts, powtorzen FROM dziennik_logowan WHERE powod = 'dlawienie' ORDER BY id"
    ).fetchall()


def test_dlawione_zadania_zwijaja_sie_w_jeden_wpis_na_minute(web):
    for numer in range(50):
        wpis, do = _zarezerwuj(web, T0 + timedelta(seconds=numer), dlawiony=True)
        assert do is not None and wpis > 0
    assert _dlawienia(web) == [(magazyn.ts(T0), 49)]
    # Minęła minuta od wpisu: kolejny wiersz.
    _zarezerwuj(web, T0 + timedelta(seconds=61), dlawiony=True)
    assert [p for _ts, p in _dlawienia(web)] == [49, 0]
    # Inny klucz adresu ma własny wpis.
    magazyn.zarezerwuj_probe_hasla(
        web,
        teraz=T0 + timedelta(seconds=62),
        okno_od=T0 - timedelta(hours=24),
        login="w",
        adres="198.51.100.10",
        klucz_adresu="198.51.100.10",
        etap="haslo",
        dlawiony_do=lambda _bledy: T0 + timedelta(minutes=5),
    )
    assert len(_dlawienia(web)) == 3


def test_zwijanie_nie_zmienia_decyzji_dlawienia(web):
    """Wpisy `dlawienie` (zwinięte czy nie) nie są błędami hasła: po 3
    prawdziwych błędach i serii dławionych żądań lista błędów to wciąż 3."""
    for numer in range(3):
        _wpis(web, T0 + timedelta(seconds=numer), "k", "haslo", "odmowa", "zle_haslo")
    for numer in range(20):
        magazyn.zarezerwuj_probe_hasla(
            web,
            teraz=T0 + timedelta(seconds=10 + numer),
            okno_od=T0 - timedelta(hours=24),
            login="w",
            adres="k",
            klucz_adresu="k",
            etap="haslo",
            dlawiony_do=lambda _bledy: T0 + timedelta(minutes=10),
        )
    assert len(magazyn.bledne_hasla_adresu(web, "k", T0 - timedelta(hours=1))) == 3
    assert len(_dlawienia(web)) == 1


def test_proba_hasla_nie_zwija_sie(web):
    """Hasło sprawdzane (nie dławione) zawsze dostaje własny wpis."""
    wpisy = {_zarezerwuj(web, T0 + timedelta(seconds=n), dlawiony=False)[0] for n in range(5)}
    assert len(wpisy) == 5
