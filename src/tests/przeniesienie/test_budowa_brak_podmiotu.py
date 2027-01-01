"""Stara baza bez wiersza podmiot: jedna odmowa przed ładowaniem, bez wpisów oznaczonych jako cudze.

Stara baza jest tworzona w katalogu tymczasowym, z danymi fikcyjnymi.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, zrodlo
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))

WZORZEC = """tabela|kolumna|typ
podmiot|id|INTEGER
podmiot|entity_id|TEXT
wplata|id|INTEGER
wplata|entity_id|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

LOS = """stara|los|nowa|modul|powod
podmiot|scala|podmiot_nowy|rdzen|test
wplata|scala|wplata_nowa|rdzen|test
"""

OPIS = """[[tabela]]
stara = "podmiot"
nowe = ["podmiot_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id FROM podmiot_nowy"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"

[[tabela]]
stara = "wplata"
nowe = ["wplata_nowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM wplata_nowa"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
"""


@pytest.fixture
def stara_bez_podmiotu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """Stara baza z wpłatami, ale bez wiersza podmiot. Zwraca katalog i listę wywołań `zaladuj`."""
    wywolania: list[str] = []

    def zaladuj(_z: object, _conn: object, _moduly: object, _wybory: object, _zegar: object) -> WynikLadowania:
        wywolania.append("zaladuj")
        return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())

    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa, "zaladuj", zaladuj)
    (tmp_path / "config.toml").write_text('[firma]\nforma_prawna = "JDG"\n', encoding="utf-8")

    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT)")
    stara.execute("CREATE TABLE wplata (id INTEGER PRIMARY KEY, entity_id TEXT)")
    stara.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
    stara.executemany("INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)])
    stara.executemany("INSERT INTO wplata VALUES (?, ?)", [(1, "1122003017"), (2, "1122003017")])
    stara.commit()
    stara.close()
    return tmp_path, wywolania


@pytest.mark.parametrize(("moduly", "czesciowo"), [(("rdzen",), True), ((), True), ((), False)])
def test_brak_wiersza_podmiot_odmawia_przed_ladowaniem(
    stara_bez_podmiotu: tuple[Path, list[str]], moduly: tuple[str, ...], czesciowo: bool
) -> None:
    katalog, wywolania = stara_bez_podmiotu

    with pytest.raises(Odmowa) as blad:
        budowa.zbuduj(
            katalog / "stara.sqlite",
            katalog / "config.toml",
            katalog / "nowa.sqlite",
            moduly,
            (),
            ZEGAR,
            czesciowo=czesciowo,
        )

    # Jedna odmowa z kodem firmy, bez zalecenia usuwania wpłat, a ładowanie i nowa baza nie powstają.
    assert blad.value.kod == "firma.brak"
    assert "Usuń" not in blad.value.co_dalej
    assert "Nic nie zostało usunięte" in blad.value.komunikat
    assert wywolania == []
    assert not (katalog / "nowa.sqlite").exists()
