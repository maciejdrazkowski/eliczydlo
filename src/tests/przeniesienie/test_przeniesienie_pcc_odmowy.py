"""Odmowy czynności cywilnoprawnych: sprzeczne wiersze, zły czas zapisu i bajty w polach czytanych poza wierszem."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.ladowanie import zaladuj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
MIGRACJE = KORZEN / "core" / "migrations"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
TS_ZAPIS = "2026-11-05T09:00:00.000Z"
TS_COFNIECIE = "2026-11-06T10:00:00.000Z"
KOD = "przeniesienie.zapis_odrzucony"


@pytest.fixture
def pary(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    kopia = tmp_path / "stara.sqlite"
    conn = sqlite3.connect(kopia)
    conn.executescript(
        """
        CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
        INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) VALUES (1, 'ENT-FIK-1', 'Firma fikcyjna', '');
        CREATE TABLE dziennik_zdarzen (
          id INTEGER PRIMARY KEY, ts TEXT, operacja TEXT, encja TEXT, dane_przed TEXT, dane_po TEXT,
          command_id TEXT, source TEXT, reason TEXT, entity_id TEXT, encja_id INTEGER);
        """
    )
    for plik in (MIGRACJE / "0181_czynnosc_cywilnoprawna.sql", MIGRACJE / "0282_czynnosc_pozyczka_wspolnika.sql"):
        conn.executescript(plik.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    yield kopia, tmp_path / "nowa.sqlite"


def _zapisz_stara(kopia: Path, rodzaj: str, dzien: str, grosze: int) -> int:
    conn = sqlite3.connect(kopia)
    conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) VALUES (?, ?, ?, NULL)",
        (rodzaj, dzien, grosze),
    )
    nr = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_po, source, encja_id, entity_id) "
        "VALUES (?, 'czynnosc_cywilnoprawna.zapisz', 'czynnosc_cywilnoprawna', ?, 'cli', ?, 'ENT-FIK-1')",
        (TS_ZAPIS, json.dumps({"rodzaj": rodzaj, "data": dzien, "wartosc_grosze": grosze}), nr),
    )
    conn.commit()
    conn.close()
    return nr


def _wycofaj(kopia: Path, nr: int, *, usun_czynnosc: bool) -> None:
    """Wpis wycofania czynności. Bez `usun_czynnosc` wiersz czynności zostaje w tabeli."""
    conn = sqlite3.connect(kopia)
    if usun_czynnosc:
        conn.execute("DELETE FROM czynnosc_cywilnoprawna WHERE id = ?", (nr,))
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, dane_przed, source, encja_id, entity_id, reason) "
        "VALUES (?, 'czynnosc_cywilnoprawna.wycofaj', 'czynnosc_cywilnoprawna', ?, 'cli', ?, 'ENT-FIK-1', 'pomyłka')",
        (TS_COFNIECIE, json.dumps({"rodzaj": "zakup_od_osoby_prywatnej", "data": "2026-03-10",
                                   "wartosc_grosze": 100000, "pozyczkodawca": None, "podatek_zl": 0}), nr),
    )
    conn.commit()
    conn.close()


def _ustaw(kopia: Path, sql: str, *parametry: object) -> None:
    conn = sqlite3.connect(kopia)
    conn.execute(sql, parametry)
    conn.commit()
    conn.close()


def _przenies(kopia: Path, nowa: Path):  # type: ignore[no-untyped-def]
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    conn.execute("BEGIN IMMEDIATE")
    z = Zrodlo(polaczenie=sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True), konfiguracja={})
    wynik = zaladuj(z, conn, ("pcc", "rdzen_dziennik"), (), ZEGAR)
    conn.execute("COMMIT")
    conn.close()
    return wynik


def _odmowy_z_opisem(wynik, opis: str) -> list:  # type: ignore[no-untyped-def]
    return [o for o in wynik.odmowy if o.kod == KOD and o.opis == opis]


def test_zywy_wiersz_i_wycofanie_tej_samej_czynnosci_daja_odmowe(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    nr = _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-03-10", 100000)
    _wycofaj(kopia, nr, usun_czynnosc=False)

    wynik = _przenies(kopia, nowa)

    odmowy = _odmowy_z_opisem(wynik, "Czynność ma wiersz w tabeli i wpis wycofania w dzienniku.")
    assert len(odmowy) == 1
    assert [(z.stara_tabela, z.stare_id) for z in odmowy[0].zrodla] == [("czynnosc_cywilnoprawna", str(nr))]


def test_zly_czas_zapisu_daje_odmowe_wiersza(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    nr = _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-03-10", 100000)
    _ustaw(kopia, "UPDATE czynnosc_cywilnoprawna SET wpisano_ts = '2026-11-05 09:00' WHERE id = ?", nr)

    wynik = _przenies(kopia, nowa)

    odmowy = _odmowy_z_opisem(wynik, "Czynność nie ma czasu zapisu w UTC z milisekundami.")
    assert len(odmowy) == 1
    assert [(z.stara_tabela, z.stare_id) for z in odmowy[0].zrodla] == [("czynnosc_cywilnoprawna", str(nr))]
    conn = sqlite3.connect(nowa)
    assert conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone() == (0,)
    conn.close()


def test_bajty_zamiast_tekstu_w_wierszu_daja_odmowe_tylko_tego_wiersza(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    zly = _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-03-10", 100000)
    _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-04-10", 200000)
    _ustaw(kopia, "UPDATE czynnosc_cywilnoprawna SET entity_id = ? WHERE id = ?", b"\xff\xfe", zly)

    wynik = _przenies(kopia, nowa)

    odmowy = [o for o in wynik.odmowy if o.kod == KOD]
    assert [[(z.stara_tabela, z.stare_id) for z in o.zrodla] for o in odmowy] == [
        [("czynnosc_cywilnoprawna", str(zly))],
    ]
    conn = sqlite3.connect(nowa)
    assert conn.execute("SELECT dzien FROM czynnosc_cywilnoprawna").fetchall() == [("2026-04-10",)]
    conn.close()


def test_bajty_w_czasie_zapisu_w_dzienniku_daja_odmowe_wpisu(pary: tuple[Path, Path]) -> None:
    kopia, nowa = pary
    nr = _zapisz_stara(kopia, "zakup_od_osoby_prywatnej", "2026-03-10", 100000)
    _wycofaj(kopia, nr, usun_czynnosc=True)
    conn = sqlite3.connect(kopia)
    zapis_id = int(
        conn.execute("SELECT id FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.zapisz'").fetchone()[0]
    )
    conn.close()
    _ustaw(kopia, "UPDATE dziennik_zdarzen SET ts = ? WHERE id = ?", b"\xff\xfe", zapis_id)

    wynik = _przenies(kopia, nowa)

    # Zły czas wpisu zapisu zatrzymuje ten wpis, a nie całe ładowanie. Wpis dziennika zgłasza to samo pole.
    assert any(
        o.kod == KOD and [(z.stara_tabela, z.stare_id) for z in o.zrodla] == [("dziennik_zdarzen", str(zapis_id))]
        for o in wynik.odmowy
    )
