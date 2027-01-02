"""Nieudane sprawdzenie starej bazy w pasku alarmu: zajęta baza, błąd odczytu, brak configu i inny błąd SQLite.

Nieudane sprawdzenie ma własny tekst na pasku i nie wygląda jak brak zmian. Dane są fikcyjne.
"""

from __future__ import annotations

import json
import logging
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
TEKST_NIE_SPRAWDZONO = "Nie udało się sprawdzić, czy stary program dopisał dane. Brak paska nie oznacza braku zmian."
TEKST_ZAJETEJ = "Bazę trzyma inny program. Dane są całe. Zamknij drugie okno programu."


def _konfiguracja(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _przelaczona_firma(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    # Stara baza z kontrahentem, nowy plik ze skrótami zapisanymi przy przełączeniu i znacznik firmy NOWA
    stara = tmp_path / "eliczydlo.db"
    with closing(sqlite3.connect(stara)) as conn:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, 'Kontrahent testowy')")
        conn.commit()
        skroty = alarm.skroty_starej(conn)
    nowa = sqlite3.connect(tmp_path / "eliczydlo.ksiegi.sqlite")
    nowa.execute("CREATE TABLE przeniesienie_ksiag (id INTEGER PRIMARY KEY, stare_skroty_json TEXT NOT NULL)")
    nowa.execute("INSERT INTO przeniesienie_ksiag (stare_skroty_json) VALUES (?)", (json.dumps(skroty),))
    nowa.commit()
    napraw_znacznik(stara)
    return stara, nowa


def _dopisz_do_starej(stara: Path) -> None:
    # Wpis duży tak, żeby zmienił rozmiar pliku, bo tylko wtedy porównanie skrótów w ogóle się zaczyna
    with closing(sqlite3.connect(stara)) as conn:
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, ?)", ("x" * 20000,))
        conn.commit()


def _rama(tmp_path: Path, conn: sqlite3.Connection, config: Path, monkeypatch: pytest.MonkeyPatch) -> Rama:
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
        tryb=Tryb.LOKALNY,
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


def test_zajeta_stara_baza_daje_wlasny_pasek(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara, conn = _przelaczona_firma(tmp_path)
    _dopisz_do_starej(stara)
    # Drugie połączenie trzyma wyłączną blokadę, więc odczyt starej bazy dostaje BUSY
    blokada = sqlite3.connect(stara, isolation_level=None)
    blokada.execute("BEGIN EXCLUSIVE")
    try:
        pasek = _rama(tmp_path, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        blokada.rollback()
        blokada.close()
        conn.close()
    assert pasek.alarm == TEKST_ZAJETEJ
    assert "pas-blad" in _html(pasek)


def test_blad_odczytu_nie_znika_po_cichu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _stara, conn = _przelaczona_firma(tmp_path)

    def nie_udalo_sie(conn_nowa: sqlite3.Connection, plik: Path) -> tuple[str, ...]:
        raise OSError("odczyt pliku nie wyszedł")

    monkeypatch.setattr(rama, "zmienione_tabele", nie_udalo_sie)
    with caplog.at_level(logging.WARNING, logger=rama.__name__):
        try:
            pasek = _rama(tmp_path, conn, _konfiguracja(tmp_path), monkeypatch)
        finally:
            conn.close()
    assert pasek.alarm == TEKST_NIE_SPRAWDZONO
    assert pasek.alarm != ""
    assert "pas-blad" in _html(pasek)
    assert any(r.exc_info and isinstance(r.exc_info[1], OSError) for r in caplog.records)


def test_inny_blad_starej_bazy_nie_wyglada_jak_brak_zmian(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stara, conn = _przelaczona_firma(tmp_path)

    def zepsuta(conn_nowa: sqlite3.Connection, plik: Path) -> tuple[str, ...]:
        raise alarm.BladStarejBazy(zajeta=False, uszkodzona=False)

    monkeypatch.setattr(rama, "zmienione_tabele", zepsuta)
    try:
        pasek = _rama(tmp_path, conn, _konfiguracja(tmp_path), monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm == TEKST_NIE_SPRAWDZONO


def test_brak_configu_firmy_pokazuje_przyczyne_zamiast_braku_paska(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stara, conn = _przelaczona_firma(tmp_path)
    brak = tmp_path / "brak-configu.toml"
    try:
        pasek = _rama(tmp_path, conn, brak, monkeypatch)
    finally:
        conn.close()
    assert pasek.alarm.startswith(TEKST_NIE_SPRAWDZONO)
    assert "Nie ma configu firmy" in pasek.alarm
    assert "pas-blad" in _html(pasek)
