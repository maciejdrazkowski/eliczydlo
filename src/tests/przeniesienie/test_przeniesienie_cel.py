"""Zapis do nowej bazy: numery z rezerwacji, odpowiedzi użytkownika i czas wiersza.

Każdy test działa na bazie w katalogu tymczasowym. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.cel import (
    Cel,
    Pochodzenie,
    RodzajOdpowiedzi,
    WyborSprawy,
)
from eliczydlo.silnik.zegar import Zegar

# Tabele dziennika leżą w migracji 0002, a test potrzebuje ich bez pełnej bazy.
MIGRACJA_KSIEG = (
    Path(eliczydlo.__file__).parent / "silnik" / "baza" / "migracje" / "0002_przeniesienie.sql"
).read_text(encoding="utf-8")

# Chwila w UTC. Wiersz bez `utworzono` ma dostać 08:30 UTC, a nie czas w strefie Warszawy.
ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))

# Tabela `przeniesienie_id` powstaje w migracji 0001_rdzen. Tutaj jest jej tylko kształt, bo test jest osobny.
SCHEMAT_PROBNY = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id)) STRICT;
CREATE TABLE deklaracja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  obliczenie_id INTEGER,
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE obliczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opis TEXT NOT NULL,
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE podstawa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kwota_gr INTEGER,
  utworzono TEXT NOT NULL) STRICT;
"""

DEKLARACJA = Pochodzenie("deklaracja", "7")
ZRODLA_PODSTAWY = (Pochodzenie("podstawa", "1"),)
KOD_KWOTY = "podstawa.kwota"


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    conn.executescript(SCHEMAT_PROBNY + MIGRACJA_KSIEG)
    yield conn
    conn.close()


def _id_sprawy_kwoty(baza: sqlite3.Connection) -> str:
    # Id sprawy zna się dopiero po pierwszym zapytaniu, więc najpierw zadajemy pytanie bez wyboru.
    cel = Cel(baza, (), ZEGAR)
    cel.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu")
    return cel.sprawy[0].sprawa


def test_obliczenie_z_fazy_4_dostaje_numer_zarezerwowany_w_fazie_2(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)
    # Wiersz 5 już istnieje, więc następny wolny numer to 6.
    cel.wstaw("obliczenie", {"opis": "stary"}, zrodla=(Pochodzenie("obliczenie", "5"),), id=5)

    numer = cel.rezerwuj(DEKLARACJA, "obliczenie")
    cel.wstaw("deklaracja", {"obliczenie_id": numer}, zrodla=(DEKLARACJA,))
    wynik = cel.wstaw("obliczenie", {"opis": "rachunek"}, zrodla=(DEKLARACJA,))

    assert numer == 6
    assert wynik == 6
    assert cel.nowe_id(DEKLARACJA, "obliczenie") == 6
    assert baza.execute("SELECT obliczenie_id FROM deklaracja").fetchone()[0] == 6


def test_wiersz_bez_rezerwacji_nie_zajmuje_zarezerwowanego_numeru(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)
    numer = cel.rezerwuj(DEKLARACJA, "obliczenie")
    inny = cel.wstaw("obliczenie", {"opis": "inny"}, zrodla=(Pochodzenie("obliczenie", "9"),))

    assert numer == 1
    assert inny == 2


def test_rezerwacja_bez_wiersza_daje_odmowe_wiszace_wskazanie(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)
    cel.rezerwuj(DEKLARACJA, "obliczenie")

    assert cel.nowe_id(DEKLARACJA, "obliczenie") is None
    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.wiszace_wskazanie"]


def test_kwota_bez_wyboru_oddaje_none_i_jedna_sprawe(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)

    assert cel.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu") is None
    assert cel.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu") is None
    assert len(cel.sprawy) == 1
    assert cel.sprawy[0].rodzaj is RodzajOdpowiedzi.KWOTA


def test_kwota_z_wyboru_daje_decimal(baza: sqlite3.Connection) -> None:
    sprawa = _id_sprawy_kwoty(baza)
    cel = Cel(baza, (WyborSprawy(sprawa, "12400.00", "fikcyjny powód"),), ZEGAR)

    wynik = cel.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu")

    assert wynik == Decimal("12400.00")
    assert str(wynik) == "12400.00"
    assert cel.sprawy == ()


@pytest.mark.parametrize("wybor", ["12400,00", "-1.00", "1.005"])
def test_kwota_nieczytelna_zostawia_sprawe_otwarta(baza: sqlite3.Connection, wybor: str) -> None:
    sprawa = _id_sprawy_kwoty(baza)
    cel = Cel(baza, (WyborSprawy(sprawa, wybor, ""),), ZEGAR)

    assert cel.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu") is None
    assert [s.sprawa for s in cel.sprawy] == [sprawa]


def test_przyjecie_roznicy_wymaga_wyboru_uzytkownika(baza: sqlite3.Connection) -> None:
    sprawa = _id_sprawy_kwoty(baza)
    cel = Cel(baza, (), ZEGAR)
    with pytest.raises(ValueError):
        cel.przyjmij_roznice(ZRODLA_PODSTAWY[0], "kwota_gr", sprawa)

    odpowiedz = Cel(baza, (WyborSprawy(sprawa, "12400.00", ""),), ZEGAR)
    odpowiedz.kwota(KOD_KWOTY, ZRODLA_PODSTAWY, "Podstawa ekwiwalentu")
    odpowiedz.przyjmij_roznice(ZRODLA_PODSTAWY[0], "kwota_gr", sprawa)
    assert [r.sprawa for r in odpowiedz.przyjete] == [sprawa]


def test_wiersz_bez_utworzono_dostaje_chwile_zegara(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)
    nowe = cel.wstaw("podstawa", {"kwota_gr": 100}, zrodla=ZRODLA_PODSTAWY)

    zapis = baza.execute("SELECT utworzono FROM podstawa WHERE id = ?", (nowe,)).fetchone()[0]
    assert zapis == "2026-10-05T08:30:00.000Z"


def test_wiersz_z_utworzono_zachowuje_stary_czas(baza: sqlite3.Connection) -> None:
    cel = Cel(baza, (), ZEGAR)
    nowe = cel.wstaw(
        "podstawa",
        {"kwota_gr": 200, "utworzono": "2026-01-02T03:04:05.006Z"},
        zrodla=(Pochodzenie("podstawa", "2"),),
    )

    zapis = baza.execute("SELECT utworzono FROM podstawa WHERE id = ?", (nowe,)).fetchone()[0]
    assert zapis == "2026-01-02T03:04:05.006Z"


def test_tabele_dziennika_przeniesienia_tworzy_migracja_0002() -> None:
    # Tabele dziennika tworzy migracja, a nie kod, więc kolumny sprawdza się na jej wyniku.
    conn = sqlite3.connect(":memory:")
    conn.executescript(MIGRACJA_KSIEG)
    try:
        ksiegi = tuple(wiersz[1] for wiersz in conn.execute("PRAGMA table_info(przeniesienie_ksiag)"))
        dziennik = tuple(wiersz[1] for wiersz in conn.execute("PRAGMA table_info(przeniesienie_dziennik)"))
    finally:
        conn.close()
    assert ksiegi == (
        "id",
        "id_polecenia",
        "rozpoczeto",
        "zakonczono",
        "wersja_programu",
        "stara_migracja",
        "kopia_sha256",
        "stare_skroty_json",
        "nowe_skroty_json",
        "granica_dziennika",
        "blokady_json",
        "wybory_json",
        "raport_json",
        "utworzono",
    )
    assert dziennik == ("dziennik_id", "stara_tabela", "stare_id")
