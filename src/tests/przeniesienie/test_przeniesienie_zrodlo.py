"""Czytnik starej bazy: mała stara baza i wzorzec schematu w katalogu tymczasowym.

Żadnej prawdziwej bazy nie otwiera się, a wzorzec podmieniamy na mały, żeby test
kontrolował jeden warunek naraz.
"""

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import zrodlo
from eliczydlo.przeniesienie.zrodlo import otworz_kopie
from eliczydlo.silnik.odmowa import Odmowa

WZORZEC = """tabela|kolumna|typ
ekwiwalent|id|INTEGER
ekwiwalent|kwota|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

CONFIG = """[firma]
forma_prawna = "JDG"

[backup]
liczba = 7
"""


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _stara_baza(
    katalog: Path,
    *,
    migracje: tuple[str, ...] = ("0001_start", "0267_utc"),
    dodatkowa_kolumna: bool = False,
) -> Path:
    plik = katalog / "stara.db"
    conn = sqlite3.connect(plik)
    try:
        conn.execute("CREATE TABLE ekwiwalent (id INTEGER PRIMARY KEY, kwota TEXT)")
        conn.execute("INSERT INTO ekwiwalent (id, kwota) VALUES (1, '100.00')")
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.executemany(
            "INSERT INTO schema_migrations (wersja) VALUES (?)", [(w,) for w in migracje]
        )
        if dodatkowa_kolumna:
            conn.execute("ALTER TABLE ekwiwalent ADD COLUMN uwaga TEXT")
        conn.commit()
    finally:
        conn.close()
    return plik


def test_otworz_kopie_nie_zmienia_bajtow_starego_pliku(swiat: Path) -> None:
    stara = _stara_baza(swiat)
    przed = stara.read_bytes()

    zrodlo_starego = otworz_kopie(stara, swiat / "config.toml")
    assert list(zrodlo_starego.wiersze("ekwiwalent")) == [{"id": 1, "kwota": "100.00"}]
    zrodlo_starego.zamknij()

    assert stara.read_bytes() == przed


def test_zapis_przez_zrodlo_to_blad(swiat: Path) -> None:
    stara = _stara_baza(swiat)
    przed = stara.read_bytes()

    zrodlo_starego = otworz_kopie(stara, swiat / "config.toml")
    with pytest.raises(sqlite3.OperationalError):
        zrodlo_starego.polaczenie.execute("UPDATE ekwiwalent SET kwota = '0'")
    zrodlo_starego.zamknij()

    assert stara.read_bytes() == przed


def test_brak_ostatniej_migracji_to_stary_schemat(swiat: Path) -> None:
    stara = _stara_baza(swiat, migracje=("0001_start",))

    with pytest.raises(Odmowa) as blad:
        otworz_kopie(stara, swiat / "config.toml")
    assert blad.value.kod == "przeniesienie.stary_schemat"


def test_dodatkowa_pusta_kolumna_to_kolumna_bez_losu(swiat: Path) -> None:
    stara = _stara_baza(swiat, dodatkowa_kolumna=True)

    with pytest.raises(Odmowa) as blad:
        otworz_kopie(stara, swiat / "config.toml")
    assert blad.value.kod == "przeniesienie.kolumna_bez_losu"


def _stara_baza_z_tabelami(katalog: Path, ddl: tuple[str, ...]) -> Path:
    # Stara baza z podanymi tabelami i pełną listą migracji, żeby sprawdzać tylko schemat.
    plik = katalog / "stara.db"
    conn = sqlite3.connect(plik)
    try:
        for zapytanie in ddl:
            conn.execute(zapytanie)
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.executemany(
            "INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)]
        )
        conn.commit()
    finally:
        conn.close()
    return plik


@pytest.mark.parametrize(
    "ddl",
    [
        pytest.param(("CREATE TABLE ekwiwalent (id INTEGER PRIMARY KEY)",), id="brak_kolumny"),
        pytest.param(("CREATE TABLE ekwiwalent (id INTEGER PRIMARY KEY, kwota INTEGER)",), id="inny_typ"),
        pytest.param((), id="brak_tabeli"),
    ],
)
def test_brak_kolumny_inny_typ_albo_tabela_to_stary_schemat(swiat: Path, ddl: tuple[str, ...]) -> None:
    stara = _stara_baza_z_tabelami(swiat, ddl)
    przed = stara.read_bytes()

    with pytest.raises(Odmowa) as blad:
        otworz_kopie(stara, swiat / "config.toml")
    assert blad.value.kod == "przeniesienie.stary_schemat"
    assert stara.read_bytes() == przed
