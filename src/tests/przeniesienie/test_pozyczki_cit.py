"""Przeniesienie pożyczek ze wspólnikiem z modułu cit.

Stara baza powstaje z prawdziwej migracji 0162, w katalogu tymczasowym, z danymi fikcyjnymi.
Czas zapisu wpisuje sama migracja przez DEFAULT, więc test go nie podaje i sprawdza, że przechodzi bez zmian.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.moduly.cit import pozyczki
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
MIGRACJA_POZYCZKI = KORZEN / "core" / "migrations" / "0162_pozyczka_wspolnika.sql"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


@pytest.fixture
def stara(tmp_path: Path) -> Path:
    kopia = tmp_path / "stara.sqlite"
    conn = sqlite3.connect(kopia)
    # Wyzwalacz z migracji czyta podmiot, więc stary program ma tę tabelę.
    conn.execute("CREATE TABLE podmiot (entity_id TEXT NOT NULL)")
    conn.executescript(MIGRACJA_POZYCZKI.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return kopia


def _wstaw(kopia: Path, *, utworzono: str | None = None) -> None:
    conn = sqlite3.connect(kopia)
    if utworzono is None:
        # Bez podania czasu działa DEFAULT z migracji 0162, tak jak w starym programie.
        conn.execute(
            "INSERT INTO pozyczka_wspolnika (kierunek, wspolnik, data, kwota_grosze) "
            "VALUES ('od_wspolnika', 'Jan Fikcyjny', '2026-05-04', 100000)"
        )
    else:
        conn.execute(
            "INSERT INTO pozyczka_wspolnika (kierunek, wspolnik, data, kwota_grosze, utworzono_ts) "
            "VALUES ('od_wspolnika', 'Jan Fikcyjny', '2026-05-04', 100000, ?)",
            (utworzono,),
        )
    conn.commit()
    conn.close()


def _przenies(tmp_path: Path, kopia: Path) -> tuple[Cel, sqlite3.Connection]:
    nowa = tmp_path / "nowa.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    conn.execute("BEGIN IMMEDIATE")
    c = Cel(conn, (), ZEGAR)
    polaczenie = sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True)
    z = Zrodlo(polaczenie=polaczenie, konfiguracja={})
    pozyczki(z, c)
    polaczenie.close()
    conn.execute("COMMIT")
    return c, conn


def test_domyslny_czas_zapisu_przechodzi_bez_zmian(stara: Path, tmp_path: Path) -> None:
    # Stary program zapisuje czas przez DEFAULT migracji 0162, czyli UTC z milisekundami i końcówką Z.
    _wstaw(stara)
    (czas_stary,) = sqlite3.connect(stara).execute("SELECT utworzono_ts FROM pozyczka_wspolnika").fetchone()
    c, conn = _przenies(tmp_path, stara)
    assert c.odmowy == ()
    assert conn.execute("SELECT wspolnik_nazwa, kwota_gr, data, utworzono FROM pozyczka_wspolnika").fetchall() == [
        ("Jan Fikcyjny", 100000, "2026-05-04", czas_stary),
    ]
    assert CZAS_UTC.fullmatch(czas_stary)
    conn.close()


def test_czas_bez_utc_odmawia_tylko_ten_wiersz(stara: Path, tmp_path: Path) -> None:
    # Czas bez strefy nie jest w UTC, więc wiersz dostaje odmowę, a przeniesienie nie wywala się wyjątkiem.
    _wstaw(stara, utworzono="2026-05-04 09:15:02")
    c, conn = _przenies(tmp_path, stara)
    (odmowa,) = c.odmowy
    assert odmowa.kod == "przeniesienie.zapis_odrzucony"
    assert conn.execute("SELECT COUNT(*) FROM pozyczka_wspolnika").fetchone() == (0,)
    conn.close()
