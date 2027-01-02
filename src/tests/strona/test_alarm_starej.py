"""Pasek alarmu w ramie: zmiana starego pliku firmy NOWA, brak pliku, tryb KOPIA i uszkodzona stara baza."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.przeniesienie import alarm
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import napraw_znacznik
from eliczydlo.strona import rama
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama

ZEGAR = Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
TEKST_USZKODZONEJ = "Plik bazy jest uszkodzony. Odtwórz kopię."


def _konfiguracja(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _stara_baza(tmp_path: Path) -> Path:
    stara = tmp_path / "eliczydlo.db"
    with closing(sqlite3.connect(stara)) as conn:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, 'Kontrahent testowy')")
        conn.commit()
    return stara


def _skroty_starej(stara: Path) -> dict[str, str]:
    with closing(sqlite3.connect(stara)) as conn:
        return alarm.skroty_starej(conn)


def _nowa_baza(tmp_path: Path, skroty: dict[str, str]) -> sqlite3.Connection:
    # Połączenie z nowym plikiem, w którym leży wpis o skrótach zapisanych przy przełączeniu
    conn = sqlite3.connect(tmp_path / "eliczydlo.ksiegi.sqlite")
    conn.execute("CREATE TABLE przeniesienie_ksiag (id INTEGER PRIMARY KEY, stare_skroty_json TEXT NOT NULL)")
    conn.execute("INSERT INTO przeniesienie_ksiag (stare_skroty_json) VALUES (?)", (json.dumps(skroty),))
    conn.commit()
    return conn


def _przelaczona_firma(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    """Firma NOWA: stara baza z kontrahentem, nowy plik i znacznik zapisany po przełączeniu."""
    stara = _stara_baza(tmp_path)
    conn = _nowa_baza(tmp_path, _skroty_starej(stara))
    napraw_znacznik(stara)
    return stara, conn


def _rama(tmp_path: Path, tryb: Tryb, conn: sqlite3.Connection | None, config: Path, monkeypatch: pytest.MonkeyPatch) -> Rama:
    # Menu dostaje `tylko_lokalnie` od ramy, więc atrapa przyjmuje też słowa kluczowe
    monkeypatch.setattr(rama, "menu", lambda *_, **__: ())
    app = FastAPI()
    app.state.rejestr = Rejestr(moduly=())
    app.state.ekrany = ()
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
        "app": app,
    }
    ust = UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://testserver",
        stan=None,
        zegar=ZEGAR,
    )
    k = cast(
        Kontekst,
        SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(nazwa="Firma testowa"), conn=conn, config=config),
    )
    return rama.zbuduj_rame(Request(scope), ust, k)


def _html(pasek: Rama) -> str:
    return zbuduj_srodowisko(lambda: "token-testowy").get_template("baza.html").render(rama=pasek)


def test_bez_zmian_nie_ma_paska(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara, conn = _przelaczona_firma(tmp_path)
    try:
        pasek = _rama(tmp_path, Tryb.LOKALNY, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm == ""
    assert "pas-blad" not in _html(pasek)
    assert stara.exists()


def test_wpis_dopisany_do_starej_bazy_daje_pasek_z_nazwa_tabeli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara, conn = _przelaczona_firma(tmp_path)
    try:
        # Wpis duży tak, żeby zmienił rozmiar pliku, bo tylko wtedy porównanie skrótów w ogóle się zaczyna
        with closing(sqlite3.connect(stara)) as stary:
            stary.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, ?)", ("x" * 20000,))
            stary.commit()
        pasek = _rama(tmp_path, Tryb.LOKALNY, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert "kontrahent" in pasek.alarm
    assert "pas-blad" in _html(pasek)
    assert "Odinstaluj stary program." in pasek.alarm


def test_brak_starego_pliku_nie_daje_bledu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Firma założona w nowym programie: nowy plik istnieje, starego nie ma
    conn = _nowa_baza(tmp_path, {"kontrahent": "0" * 64})
    try:
        pasek = _rama(tmp_path, Tryb.LOKALNY, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm == ""


def test_kopia_nie_czyta_starej_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara, conn = _przelaczona_firma(tmp_path)
    try:
        with closing(sqlite3.connect(stara)) as stary:
            stary.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, ?)", ("x" * 20000,))
            stary.commit()

        def nie_wolno(conn_nowa: sqlite3.Connection, plik: Path) -> tuple[str, ...]:
            raise AssertionError("tryb KOPIA nie może czytać starej bazy")

        monkeypatch.setattr(rama, "zmienione_tabele", nie_wolno)
        pasek = _rama(tmp_path, Tryb.KOPIA, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm == ""


def test_uszkodzona_stara_baza_nie_przewraca_strony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara, conn = _przelaczona_firma(tmp_path)
    try:
        stara.write_bytes(b"to nie jest baza SQLite" * 200)
        pasek = _rama(tmp_path, Tryb.LOKALNY, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm == TEKST_USZKODZONEJ
    assert TEKST_USZKODZONEJ in _html(pasek)
