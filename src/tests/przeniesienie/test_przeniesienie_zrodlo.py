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


def test_ustawienie_czyta_klucz_z_kropka(swiat: Path) -> None:
    zrodlo_starego = otworz_kopie(_stara_baza(swiat), swiat / "config.toml")

    assert zrodlo_starego.ustawienie("firma.forma_prawna") == "JDG"
    assert zrodlo_starego.ustawienie("backup.liczba") == "7"
    assert zrodlo_starego.ustawienie("firma.brak") is None
    assert zrodlo_starego.ustawienie("firma") is None
    zrodlo_starego.zamknij()
