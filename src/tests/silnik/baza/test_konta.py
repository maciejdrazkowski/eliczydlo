"""`web.db` zakładany przez `silnik.baza.konta`: schemat równy schematowi `konta.magazyn`, prawa 0660, blokada próby.

Dane są fikcyjne.
"""

from __future__ import annotations

import inspect
import json
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc

SRC = Path(__file__).resolve().parents[3]
T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LIMIT = 5


def zrzut(conn: sqlite3.Connection) -> dict[str, object]:
    """Schemat w postaci do porównania: obiekty bez białych znaków, kolumny z `PRAGMA table_info`, wersja.
    Ta funkcja idzie też do osobnego procesu (`inspect.getsource`), więc nie korzysta z niczego spoza siebie."""
    obiekty = {
        nazwa: {"typ": typ, "tabela": tabela, "sql": "".join(sql.split())}
        for nazwa, typ, tabela, sql in list(
            conn.execute("SELECT name, type, tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL")
        )
    }
    tabele = [str(w[0]) for w in list(conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))]
    kolumny = {tabela: [list(w) for w in list(conn.execute(f"PRAGMA table_info({tabela})"))] for tabela in tabele}
    return {
        "obiekty": obiekty,
        "kolumny": kolumny,
        "wersja": conn.execute("PRAGMA user_version").fetchone()[0],
    }


def test_schemat_nowego_pliku_rowny_schematowi_konta_magazyn(tmp_path: Path) -> None:
    # Stary program zakłada `web.db` w osobnym procesie, bo jego moduł nie może wejść do nowego.
    skrypt = (
        "import json, sqlite3, sys\n"
        "from pathlib import Path\n"
        "from eliczydlo.konta import magazyn\n"
        + inspect.getsource(zrzut)
        + "conn = magazyn.otworz(Path(sys.argv[1]))\n"
        + "print(json.dumps(zrzut(conn)))\n"
        + "conn.close()\n"
    )
    wynik = subprocess.run(
        [sys.executable, "-c", skrypt, str(tmp_path / "stary" / "web.db")],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    ze_starego = json.loads(wynik.stdout)
    with konta.otwarta(tmp_path / "nowy" / "web.db") as conn:
        nowy = json.loads(json.dumps(zrzut(conn)))
    assert nowy == ze_starego
    assert nowy["wersja"] == konta.WERSJA_SCHEMATU == 3
    assert "token_operacji" in nowy["kolumny"]


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_swiezy_web_db_i_wal_zapisywalne_dla_grupy(tmp_path: Path) -> None:
    # Usługa strony działa z `UMask=0007`, a `konto-zaloz` (inny użytkownik, ta sama grupa) pisze do pliku.
    sciezka = tmp_path / "web.db"
    poprzednia = os.umask(0o007)
    try:
        with konta.otwarta(sciezka):
            for plik in (sciezka, sciezka.with_name("web.db-wal")):
                assert stat.S_IMODE(plik.stat().st_mode) == 0o660, plik.name
    finally:
        os.umask(poprzednia)


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_otworz_nie_zmienia_praw_istniejacego_pliku(tmp_path: Path) -> None:
    # Gdyby `otworz` robiło chmod przy każdym wejściu, drugi użytkownik dostałby błąd na cudzym pliku.
    sciezka = tmp_path / "web.db"
    konta.otworz(sciezka).close()
    sciezka.chmod(0o600)
    konta.otworz(sciezka).close()
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o600


def test_potwierdzenie_nie_kasuje_blokady_zalozonej_w_miedzyczasie(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_id = konta.zaloz_konto(conn, "jan.fikcyjny", "skrot", teraz=T0)
        zablokowane = chwila_utc(T0 + timedelta(minutes=15))
        konta.ustaw_blokade(conn, konto_id, zablokowane_do=zablokowane, bledy=0)
        assert konta.zuzyj_drugi_skladnik(conn, konto_id, lambda: True, teraz=T0) == konta.ZABLOKOWANE
        konto = konta.konto_po_id(conn, konto_id)
        assert konto is not None and konto.zablokowane_do == zablokowane


def test_proba_drugiego_skladnika_pobierana_do_limitu(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        konto_id = konta.zaloz_konto(conn, "jan.fikcyjny", "skrot", teraz=T0)
        parametry = {"limit": LIMIT, "czas_blokady": timedelta(minutes=15), "zawieszona_po": timedelta(seconds=60)}
        numery = [konta.pobierz_probe_drugiego(conn, konto_id, teraz=T0, **parametry) for _ in range(LIMIT + 1)]
        assert numery == [1, 2, 3, 4, 5, None]
        # Próby trwające teraz nie są rozliczane jako zawieszone, więc limit dalej stoi.
        assert konta.pobierz_probe_drugiego(conn, konto_id, teraz=T0 + timedelta(seconds=5), **parametry) is None
        konto = konta.konto_po_id(conn, konto_id)
        assert konto is not None and konto.zablokowane_do is None
