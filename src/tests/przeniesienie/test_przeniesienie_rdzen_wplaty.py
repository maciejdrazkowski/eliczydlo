"""Przeniesienie wpłat do urzędów z modułu rdzen: rodzaje, kwoty w groszach, odmowy i kontrola sum.

Każdy test działa na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne.
Wartości oczekiwane są wpisane ręcznie, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
import tomllib
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo.przeniesienie.moduly.rdzen as rdzen_modul
from eliczydlo.przeniesienie import ladowanie
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
OPIS_RDZEN = Path(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml"

NOWE_TABELE = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, data TEXT NOT NULL, okres TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL, uwagi TEXT, dokument_id INTEGER, osoba_id INTEGER, rodzaj_zapisu TEXT NOT NULL,
  koryguje_id INTEGER, powod_korekty TEXT, utworzono TEXT NOT NULL);
"""


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.execute(
        "CREATE TABLE wplata (id INTEGER PRIMARY KEY, rodzaj TEXT, data_wplaty TEXT, okres TEXT, kwota TEXT, "
        "uwagi TEXT, utworzono TEXT, entity_id TEXT, dokument_id INTEGER)"
    )
    conn.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL, nazwa TEXT, utworzono_ts TEXT)")
    yield conn
    conn.close()


@pytest.fixture
def nowa_baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    conn.executescript(NOWE_TABELE)
    yield conn
    conn.close()


def _wplata(stara: sqlite3.Connection, id_: int, rodzaj: str, kwota: str, okres: str = "2026-09") -> None:
    stara.execute(
        "INSERT INTO wplata (id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (id_, rodzaj, "2026-10-05", okres, kwota, None, "2026-10-05 09:00:00"),
    )


def _wplaty_testowe(stara: sqlite3.Connection) -> None:
    _wplata(stara, 1, "skladki_zus_platnika", "100.00")
    _wplata(stara, 2, "zaliczka_pit", "1500.00")
    _wplata(stara, 3, "doplata_z_zeznania", "250.00", okres="2025-12")
    _wplata(stara, 4, "zaliczka_pit", "-20.00")


def _przenies(stara: sqlite3.Connection, nowa: sqlite3.Connection, forma: str | None) -> Cel:
    konfiguracja: Mapping[str, object] = {} if forma is None else {"firma": {"forma_prawna": forma}}
    cel = Cel(nowa, (), ZEGAR)
    rdzen_modul.zapisy(Zrodlo(polaczenie=stara, konfiguracja=konfiguracja), cel)
    return cel


def _wiersze(baza: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(wiersz) for wiersz in baza.execute(sql).fetchall()]


def test_skladki_platnika_w_jdg_daja_zus_bez_podzialu(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "skladki_zus_platnika", "100.00")
    _wplata(stara, 2, "skladki_zus_platnika", "100.00")

    cel = _przenies(stara, nowa_baza, "jdg")

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT id, rodzaj, kwota_gr FROM wplata ORDER BY id") == [
        (1, "zus_bez_podzialu", 10000),
        (2, "zus_bez_podzialu", 10000),
    ]
    # Suma 200,00 zł to 20000 gr, a liczba wierszy to dwa.
    assert _wiersze(nowa_baza, "SELECT COUNT(*), SUM(kwota_gr) FROM wplata WHERE rodzaj = 'zus_bez_podzialu'") == [(2, 20000)]


def test_dwa_zus_bez_podzialu_w_jdg_daja_ostrzezenie_2_i_200_zl(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _wplata(stara, 1, "skladki_zus_platnika", "100.00")
    _wplata(stara, 2, "skladki_zus_platnika", "100.00")

    cel = _przenies(stara, nowa_baza, "jdg")
    ladowanie._ostrzezenie_zus(nowa_baza, cel)

    assert [(o.kod, o.liczba, o.suma_gr, o.opis) for o in cel.ostrzezenia] == [
        ("przeniesienie.zus_bez_podzialu", 2, 20000, "Wpłaty ZUS bez podziału na rodzaje: 2, suma 200.00 zł.")
    ]


def test_skladki_platnika_w_spolce_daja_zus_platnika(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "skladki_zus_platnika", "100.00")
    _wplata(stara, 2, "skladki_zus_platnika", "100.00")

    cel = _przenies(stara, nowa_baza, "sp_zoo")

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT id, rodzaj, kwota_gr FROM wplata ORDER BY id") == [
        (1, "zus_platnika", 10000),
        (2, "zus_platnika", 10000),
    ]


def test_rodzaje_wplat_wedlug_tabeli_i_odsetki_poza_suma_zaliczek(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _wplata(stara, 1, "skladka_zdrowotna", "300.00")
    _wplata(stara, 2, "skladki_spoleczne_wlasciciela", "1200.00")
    _wplata(stara, 3, "zaliczka_pit", "1500.00")
    _wplata(stara, 4, "doplata_z_zeznania", "250.00", okres="2025-12")
    _wplata(stara, 5, "odsetki_zaliczek_pit", "37.00")

    cel = _przenies(stara, nowa_baza, "jdg")

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT id, rodzaj, okres, kwota_gr FROM wplata ORDER BY id") == [
        (1, "zus_zdrowotna", "2026-09", 30000),
        (2, "zus_spoleczne", "2026-09", 120000),
        (3, "pit_zaliczka", "2026-09", 150000),
        (4, "pit_roczny", "2025-12", 25000),
        (5, "pit_zaliczka_odsetki", "2026-09", 3700),
    ]
    # Odsetki mają własny rodzaj, więc suma zaliczek PIT ich nie obejmuje.
    assert _wiersze(nowa_baza, "SELECT SUM(kwota_gr) FROM wplata WHERE rodzaj = 'pit_zaliczka'") == [(150000,)]


def test_nieznany_rodzaj_wplaty_to_odmowa_bez_wiersza(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "rodzaj_z_poza_wykazu", "10.00")

    cel = _przenies(stara, nowa_baza, "jdg")

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM wplata") == [(0,)]


def test_skladka_platnika_bez_formy_firmy_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "skladki_zus_platnika", "100.00")

    cel = _przenies(stara, nowa_baza, None)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM wplata") == [(0,)]


def test_kwota_z_ulamkiem_grosza_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "zaliczka_pit", "10.005")

    cel = _przenies(stara, nowa_baza, "jdg")

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.kwota_nieczytelna"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM wplata") == [(0,)]


def test_odtworzenie_zwraca_stare_rodzaje_i_kwoty(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplaty_testowe(stara)
    _przenies(stara, nowa_baza, "jdg")
    odtworzenie = _odtworzenie_z_opisu()

    assert _wiersze(nowa_baza, f"SELECT id, rodzaj, okres, kwota FROM ({odtworzenie}) ORDER BY id") == [
        (1, "skladki_zus_platnika", "2026-09", "100.00"),
        (2, "zaliczka_pit", "2026-09", "1500.00"),
        (3, "doplata_z_zeznania", "2025-12", "250.00"),
        (4, "zaliczka_pit", "2026-09", "-20.00"),
    ]


def test_kontrola_sum_wplat_zgadza_sie_przed_i_po(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplaty_testowe(stara)
    _przenies(stara, nowa_baza, "jdg")
    kontrola = _kontrola_wplat()

    przed = stara.execute(kontrola["stary"]).fetchone()[0]
    po = nowa_baza.execute(kontrola["nowy"]).fetchone()[0]

    assert kontrola["kolumny"] == ["wplata.kwota"]
    # Suma każdego starego rodzaju: składka 100,00 zł, zaliczki 1500,00 zł minus zwrot 20,00 zł, dopłata 250,00 zł.
    assert przed == "doplata_z_zeznania=25000;skladki_zus_platnika=10000;zaliczka_pit=148000"
    assert po == przed


def _odtworzenie_z_opisu() -> str:
    return next(t["odtworzenie"] for t in _opis_rdzen()["tabela"] if t["stara"] == "wplata")


def _kontrola_wplat() -> Mapping[str, object]:
    return next(k for k in _opis_rdzen()["kontrola"] if k["nazwa"] == "wpłaty według rodzaju")


def _opis_rdzen() -> Mapping[str, object]:
    return tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))


def test_zaliczka_ryczaltu_przechodzi_na_ryczalt(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _wplata(stara, 1, "zaliczka_ryczaltu", "120.00")

    cel = _przenies(stara, nowa_baza, "jdg")

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT id, rodzaj, kwota_gr FROM wplata ORDER BY id") == [(1, "ryczalt", 12000)]
