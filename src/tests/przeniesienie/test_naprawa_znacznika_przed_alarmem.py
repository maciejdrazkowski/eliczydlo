"""Naprawa brakującego znacznika nie może uznać zmiany starego pliku sprzed naprawy za stan wyjściowy."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from eliczydlo.przeniesienie import alarm
from eliczydlo.stan_firmy import napraw_znacznik, sciezka_nowej


def test_zmiana_starej_bazy_przed_naprawa_znacznika_wywoluje_alarm(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    with closing(sqlite3.connect(stara)) as conn:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, 'Kontrahent testowy')")
        conn.commit()
        skroty = alarm.skroty_starej(conn)
    with closing(sqlite3.connect(sciezka_nowej(stara))) as nowa:
        nowa.execute("CREATE TABLE przeniesienie_ksiag (id INTEGER PRIMARY KEY, stare_skroty_json TEXT NOT NULL)")
        nowa.execute("INSERT INTO przeniesienie_ksiag (stare_skroty_json) VALUES (?)", (json.dumps(skroty),))
        nowa.commit()

    # Stary program pisze po przełączeniu, a znacznika jeszcze nie ma. Naprawa zastaje już zmieniony plik.
    with closing(sqlite3.connect(stara)) as conn:
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, 'Dopisany starym programem')")
        conn.commit()
    napraw_znacznik(stara)

    with closing(sqlite3.connect(sciezka_nowej(stara))) as nowa:
        assert alarm.zmienione_tabele(nowa, stara) == ("kontrahent",)
