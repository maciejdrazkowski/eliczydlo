"""Opisy przeniesienia wskazują tylko tabele, które istnieją w nowej bazie po migracjach.

Tabela z `nowe`, której nie ma po migracjach, należy do modułu jeszcze niezbudowanego. Lista wyjątków
jest pełna: każda brakująca tabela musi w niej być, a wpis znikający po zbudowaniu modułu czerwieni test.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.budowa import OPISY_DIR
from eliczydlo.przeniesienie.dowod import dowod
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.silnik.baza import migruj, otworz

# Tabela bez migracji i moduł, do którego należy według los_tabel.tsv.
BRAKI_MODULOW = {"kontrahent_sprawdzenie": "bank"}


def _tabele_po_migracjach(katalog: Path) -> set[str]:
    conn = otworz(katalog / "nowa.sqlite")
    try:
        migruj(conn, teraz=datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc))
        return {wiersz[0] for wiersz in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def test_kazda_tabela_z_nowe_istnieje_albo_ma_wyjatek_modulu(tmp_path: Path) -> None:
    istnieja = _tabele_po_migracjach(tmp_path)

    brakujace = {
        nowa
        for plik in OPISY_DIR.glob("*.toml")
        for tabela in wczytaj(plik).tabele
        for nowa in tabela.nowe
        if nowa not in istnieja
    }

    assert brakujace == set(BRAKI_MODULOW)


def test_dowod_z_tabela_spoza_nowej_bazy_zglasza_blad_programu(tmp_path: Path) -> None:
    opis = wczytaj(OPISY_DIR / "rdzen.toml")
    tabela = next(t for t in opis.tabele if t.stara == "kontrahenci_cache")
    jedna = replace(opis, tabele=(tabela,), kontrole=())
    stara = tmp_path / "stara.sqlite"
    nowa = tmp_path / "nowa.sqlite"
    sqlite3.connect(stara).close()
    # Tabela `kontrahent` istnieje, więc brakuje tylko tabeli banku.
    nowa_conn = sqlite3.connect(nowa)
    nowa_conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY)")
    nowa_conn.close()

    # Sprawdzenie idzie przed czytaniem danych, więc brak tabeli nie daje błędu SQLite.
    with pytest.raises(ValueError, match="kontrahenci_cache.*kontrahent_sprawdzenie"):
        dowod(stara, nowa, (jedna,))
