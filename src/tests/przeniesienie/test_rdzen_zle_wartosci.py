"""Zła wartość w starej bazie daje odmowę wiersza z tabelą i numerem, a nie wyjątek.

Stara baza jest tworzona w katalogu tymczasowym, z danymi fikcyjnymi.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.moduly import rdzen, rdzen_dziennik
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))

SCHEMAT = """
CREATE TABLE profil_podatkowy (
    id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT, forma_opodatkowania TEXT,
    status_vat TEXT, wylaczenia_art113 TEXT, wczesniejsza_dzialalnosc INTEGER
);
CREATE TABLE profil_vat_spolki (id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT);
CREATE TABLE zmiana_ustawienia (
    id INTEGER PRIMARY KEY, klucz TEXT, na_wartosc TEXT, obowiazuje_od TEXT, zastosowano_ts TEXT
);
"""


def _stara(tmp_path: Path, wiersze_profili: list[tuple[object, ...]]) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.executescript(SCHEMAT)
    conn.executemany("INSERT INTO profil_podatkowy VALUES (?, ?, ?, ?, ?, ?, ?)", wiersze_profili)
    return conn


def _nowa(tmp_path: Path) -> Cel:
    nowa = otworz(tmp_path / "nowa.sqlite")
    migruj(nowa, teraz=ZEGAR.teraz())
    return Cel(nowa, (), ZEGAR)


def test_zla_data_profilu_daje_odmowe_wiersza_a_nie_wyjatek(tmp_path: Path) -> None:
    # Miesiąc 13 przechodzi GLOB w starej bazie, więc zły dzień wykrywa dopiero odczyt daty.
    stara = _stara(tmp_path, [(1, "2026-13-45", None, "skala", "czynny", None, 0)])
    c = _nowa(tmp_path)

    rdzen._profile(Zrodlo(polaczenie=stara, konfiguracja={}), c, None)

    assert [(o.kod, o.zrodla) for o in c._odmowy] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("profil_podatkowy", "1"),)),
    ]
    assert "obowiazuje_od" in c._odmowy[0].opis
    assert "Wiersz profil_podatkowy nr 1" in c._odmowy[0].opis


def test_zla_flaga_daje_odmowe_wiersza(tmp_path: Path) -> None:
    # Flaga ma CHECK 0 albo 1 w starej bazie, ale wartość spoza zbioru nie może przerwać przenoszenia.
    stara = _stara(tmp_path, [(1, "2026-01-01", None, "skala", "czynny", None, 2)])
    c = _nowa(tmp_path)

    rdzen._wczesniejsza_dzialalnosc(Zrodlo(polaczenie=stara, konfiguracja={}), c, 2026)

    assert [(o.kod, o.zrodla) for o in c._odmowy] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("profil_podatkowy", "1"),)),
    ]


def test_zla_data_zmiany_ustawienia_daje_odmowe_wiersza(tmp_path: Path) -> None:
    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.executescript(SCHEMAT)
    stara.execute(
        "INSERT INTO zmiana_ustawienia VALUES (1, 'firma.nazwa', 'nowa', '2026-02-30', '2026-03-01T10:00:00.000Z')"
    )
    c = _nowa(tmp_path)

    rdzen._zmiany_ustawien(Zrodlo(polaczenie=stara, konfiguracja={}), c)

    assert [(o.kod, o.zrodla) for o in c._odmowy] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("zmiana_ustawienia", "1"),)),
    ]


def test_dziennik_z_danymi_spoza_utf8_daje_odmowe_wpisu(tmp_path: Path) -> None:
    # Bajt spoza UTF-8 w wartości JSON daje UnicodeDecodeError. Bajty ff fe to znacznik UTF-16, który daje
    # JSONDecodeError, więc ten wariant nie sprawdzałby dekodowania UTF-8.
    c = _nowa(tmp_path)
    wpis = {
        "id": 5,
        "encja": "backup",
        "operacja": "kopia.zrobiona",
        "ts": "2027-01-01T10:00:00.000Z",
        "dane_przed": None,
        "dane_po": b'{"a": "\xff"}',
        "entity_id": None,
        "encja_id": None,
        "command_id": None,
        "source": None,
        "reason": None,
    }

    assert rdzen_dziennik._wpis(wpis, None, c) is None
    assert [(o.kod, o.zrodla) for o in c._odmowy] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("dziennik_zdarzen", "5"),)),
    ]
