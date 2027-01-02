"""Przeniesienie zwolnienia SME do `vat_procedura` i `vat_procedura_panstwo`. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import eliczydlo
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.opis import wczytaj, zarejestruj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
OPIS = KORZEN / "przeniesienie" / "opisy" / "vat.toml"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))

STARA_BAZA = """
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL);
INSERT INTO podmiot (id, entity_id) VALUES (1, 'ENT-FIK-1');
CREATE TABLE zwolnienie_sme (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numer_ex TEXT NOT NULL UNIQUE,
  numer_od TEXT NOT NULL,
  numer_do TEXT,
  uprzednie_powiadomienie TEXT,
  entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE zwolnienie_sme_panstwo (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numer_id INTEGER NOT NULL,
  panstwo TEXT NOT NULL,
  od TEXT NOT NULL,
  do TEXT,
  entity_id TEXT NOT NULL DEFAULT '',
  UNIQUE (numer_id, panstwo, od)
);
"""


def _stara(plik: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(plik)
    conn.executescript(STARA_BAZA)
    return conn


def _numer(
    stara: sqlite3.Connection,
    *,
    numer: str,
    od: str,
    do: str | None = None,
    powiadomienie: str | None = None,
    entity: str = "ENT-FIK-1",
) -> int:
    kursor = stara.execute(
        "INSERT INTO zwolnienie_sme (numer_ex, numer_od, numer_do, uprzednie_powiadomienie, entity_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (numer, od, do, powiadomienie, entity),
    )
    stara.commit()
    return int(kursor.lastrowid or 0)


def _panstwo(
    stara: sqlite3.Connection,
    *,
    numer_id: int,
    panstwo: str,
    od: str,
    do: str | None = None,
    entity: str = "ENT-FIK-1",
) -> int:
    kursor = stara.execute(
        "INSERT INTO zwolnienie_sme_panstwo (numer_id, panstwo, od, do, entity_id) VALUES (?, ?, ?, ?, ?)",
        (numer_id, panstwo, od, do, entity),
    )
    stara.commit()
    return int(kursor.lastrowid or 0)


def _przenies(tmp_path: Path, stara: Path, nazwa: str) -> tuple[WynikLadowania, Path]:
    nowa = tmp_path / f"{nazwa}.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    # Tak jak budowa przed ładowaniem: klucze obce wyłączone, a naruszenia zgłasza `zaladuj` jako odmowy.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    zrodlo = Zrodlo(
        polaczenie=sqlite3.connect(f"{stara.resolve().as_uri()}?mode=ro", uri=True),
        konfiguracja={},
    )
    try:
        wynik = zaladuj(zrodlo, conn, ("vat",), (), ZEGAR)
        conn.execute("COMMIT")
    finally:
        zrodlo.zamknij()
        conn.close()
    return wynik, nowa


def _odtworzone(nowa: Path, indeks: int) -> dict[int, dict[str, object]]:
    """Wiersze zwrócone przez odtworzenie z opisu, po numerze starego wiersza."""
    opis = wczytaj(OPIS).tabele[indeks]
    conn = sqlite3.connect(nowa)
    try:
        zarejestruj(conn)
        kursor = conn.execute(opis.odtworzenie)
        nazwy = [kolumna[0] for kolumna in kursor.description]
        return {int(wiersz[0]): dict(zip(nazwy, wiersz, strict=True)) for wiersz in kursor.fetchall()}
    finally:
        conn.close()


def _kody(wynik: WynikLadowania) -> list[str]:
    return [odmowa.kod for odmowa in wynik.odmowy]


def test_numer_przechodzi_z_koncem_a_panstwa_przy_nowym_numerze(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    numer = _numer(stara, numer="PL0000000001EX", od="2027-03-10", do="2027-09-30", powiadomienie="2027-02-20")
    _panstwo(stara, numer_id=numer, panstwo="CZ", od="2027-03-10")
    _panstwo(stara, numer_id=numer, panstwo="SK", od="2027-03-10", do="2027-06-30")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "ok")

    assert wynik.odmowy == ()
    conn = sqlite3.connect(nowa)
    try:
        numery = conn.execute(
            "SELECT id, procedura, numer, uprzednie_powiadomienie, od, \"do\" FROM vat_procedura"
        ).fetchall()
        assert len(numery) == 1
        nowy_id, procedura, numer_ex, powiadomienie, od, do = numery[0]
        assert (procedura, numer_ex, powiadomienie, od, do) == (
            "sme",
            "PL0000000001EX",
            "2027-02-20",
            "2027-03-10",
            "2027-09-30",
        )
        panstwa = conn.execute(
            'SELECT procedura_id, panstwo, od, "do" FROM vat_procedura_panstwo ORDER BY panstwo'
        ).fetchall()
        assert panstwa == [
            (nowy_id, "CZ", "2027-03-10", None),
            (nowy_id, "SK", "2027-03-10", "2027-06-30"),
        ]
    finally:
        conn.close()


def test_odtworzenie_daje_stare_wiersze(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    numer = _numer(stara, numer="PL0000000001EX", od="2027-03-10", do="2027-09-30", powiadomienie="2027-02-20")
    panstwo = _panstwo(stara, numer_id=numer, panstwo="CZ", od="2027-03-10", do="2027-09-30")
    stara.close()

    _, nowa = _przenies(tmp_path, stara_plik, "odtworzenie")

    numery = _odtworzone(nowa, 0)
    assert numery == {
        numer: {
            "id": numer,
            "numer_ex": "PL0000000001EX",
            "numer_od": "2027-03-10",
            "numer_do": "2027-09-30",
            "uprzednie_powiadomienie": "2027-02-20",
        }
    }
    panstwa = _odtworzone(nowa, 1)
    assert panstwa[panstwo]["numer_id"] == numer
    assert panstwa[panstwo]["panstwo"] == "CZ"
    assert panstwa[panstwo]["do"] == "2027-09-30"


def test_nakladajace_sie_numery_daja_odmowe_drugiego(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _numer(stara, numer="PL0000000001EX", od="2027-03-10")
    _numer(stara, numer="PL0000000002EX", od="2027-06-01")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "numery")

    assert _kody(wynik) == ["przeniesienie.okna_nakladaja_sie"]
    conn = sqlite3.connect(nowa)
    try:
        assert conn.execute("SELECT numer FROM vat_procedura").fetchall() == [("PL0000000001EX",)]
    finally:
        conn.close()


def test_obcy_podmiot_odmawia_numeru_i_jego_panstw(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    numer = _numer(stara, numer="PL0000000001EX", od="2027-03-10", entity="ENT-OBCY")
    _panstwo(stara, numer_id=numer, panstwo="CZ", od="2027-03-10")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "obcy")

    assert _kody(wynik) == ["przeniesienie.obcy_podmiot", "przeniesienie.wiszace_wskazanie"]
    conn = sqlite3.connect(nowa)
    try:
        assert conn.execute("SELECT COUNT(*) FROM vat_procedura").fetchone() == (0,)
        assert conn.execute("SELECT COUNT(*) FROM vat_procedura_panstwo").fetchone() == (0,)
    finally:
        conn.close()


def test_nakladajace_sie_okresy_panstwa_daja_odmowe_drugiego(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    numer = _numer(stara, numer="PL0000000001EX", od="2027-03-10")
    _panstwo(stara, numer_id=numer, panstwo="CZ", od="2027-03-10", do="2027-06-30")
    _panstwo(stara, numer_id=numer, panstwo="CZ", od="2027-06-01")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "panstwa")

    assert _kody(wynik) == ["przeniesienie.okna_nakladaja_sie"]
    assert len(_odtworzone(nowa, 1)) == 1
