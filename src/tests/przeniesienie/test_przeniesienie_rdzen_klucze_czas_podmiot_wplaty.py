"""Moduł rdzen: klucze configu w `ustawienie`, czas zapisu bez przeliczenia, cudzy podmiot we wpłacie.

Każdy test działa na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne. Oczekiwane wartości są
przepisane z migracji starego programu (0016, 0132, 0134), a nie wyliczone z kodu.
"""

from __future__ import annotations

import sqlite3
import tomllib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo.przeniesienie.moduly.rdzen as rdzen_modul
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
LOS = Path(rdzen_modul.__file__).resolve().parents[1] / "los_konfiguracji.tsv"

ONE_KLUCZE = (
    "firma.siedziba_wojewodztwo",
    "firma.siedziba_powiat",
    "firma.siedziba_gmina",
    "firma.siedziba_miejscowosc",
    "firma.siedziba_ulica",
    "firma.siedziba_nr_domu",
    "firma.siedziba_nr_lokalu",
    "firma.siedziba_kod_pocztowy",
    "firma.osoba_odpowiedzialna",
    "spolka.email",
    "spolka.kapital_zakladowy",
)


def _los() -> dict[str, list[str]]:
    wiersze = LOS.read_text(encoding="utf-8").splitlines()[1:]
    return {w.split("\t")[0]: w.split("\t") for w in wiersze if w}


@pytest.fixture
def los() -> dict[str, list[str]]:
    return _los()


@pytest.mark.parametrize("klucz", ONE_KLUCZE)
def test_klucz_konfiguracji_ma_los_ustawienie_bez_utraty(los: dict[str, list[str]], klucz: str) -> None:
    # Te klucze zapisuje się w `ustawienie` pod tym samym kluczem. Brak wiersza to odmowa przy budowie.
    assert klucz in los
    assert los[klucz][1:3] == ["firma", "ustawienie"]
    assert los[klucz][3] == klucz


def test_czas_zapisu_utc_z_milisekundami_przechodzi_bez_przeliczenia() -> None:
    # Stare tabele zapisują `utworzono_ts` DEFAULT strftime('%Y-%m-%dT%H:%M:%fZ') (migracje 0016, 0132, 0134).
    # Ten sam kształt w nowej bazie oznacza, że czas nie jest przeliczany.
    assert rdzen_modul._CZAS_UTC.fullmatch("2026-03-10T12:34:56.789Z")
    assert rdzen_modul._CZAS_UTC.fullmatch("2026-03-10 12:34:56") is None
    assert rdzen_modul._CZAS_UTC.fullmatch("2026-03-10T12:34:56Z") is None


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.execute(
        "CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL, nazwa TEXT, utworzono_ts TEXT)"
    )
    conn.execute(
        "CREATE TABLE wplata (id INTEGER PRIMARY KEY, rodzaj TEXT, data_wplaty TEXT, okres TEXT, kwota TEXT, "
        "uwagi TEXT, utworzono TEXT, entity_id TEXT, dokument_id INTEGER)"
    )
    yield conn
    conn.close()


def _wplata_z_entity(stara: sqlite3.Connection, entity: str | None) -> None:
    stara.execute("INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) VALUES (1, '1122003017', NULL, NULL)")
    stara.execute(
        "INSERT INTO wplata (id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono, entity_id) "
        "VALUES (1, 'zaliczka_pit', '2026-10-05', '2026-09', '1500.00', NULL, '2026-10-05 09:00:00', ?)",
        (entity,),
    )


NOWA_BAZA = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, data TEXT NOT NULL, okres TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL, uwagi TEXT, dokument_id INTEGER, osoba_id INTEGER, rodzaj_zapisu TEXT NOT NULL,
  koryguje_id INTEGER, powod_korekty TEXT, utworzono TEXT NOT NULL);
"""


def _wplaty_odmowy(stara: sqlite3.Connection) -> list[str]:
    nowa = sqlite3.connect(":memory:")
    nowa.executescript(NOWA_BAZA)
    cel = Cel(nowa, (), ZEGAR)
    rdzen_modul._wplaty(Zrodlo(polaczenie=stara, konfiguracja={"firma": {"forma_prawna": "jdg"}}), cel)
    return [o.kod for o in cel.odmowy]


def test_wplata_innego_podmiotu_jest_odmowa(stara: sqlite3.Connection) -> None:
    _wplata_z_entity(stara, "9999999999")
    assert _wplaty_odmowy(stara) == ["przeniesienie.obcy_podmiot"]


def test_wplata_tego_samego_podmiotu_nie_jest_odmowa(stara: sqlite3.Connection) -> None:
    _wplata_z_entity(stara, "1122003017")
    assert _wplaty_odmowy(stara) == []


def test_wplata_bez_entity_nie_jest_odmowa(stara: sqlite3.Connection) -> None:
    # Pusty entity_id nie niesie informacji, więc nie jest porównywany z podmiotem.
    _wplata_z_entity(stara, None)
    assert _wplaty_odmowy(stara) == []


def test_forma_z_configu_jest_mapowana_na_kod_tabeli() -> None:
    # Config ma `jdg`, a CHECK tabeli forma_prawna oczekuje `JDG`. Bez mapy budowa kończy się błędem CHECK.
    cfg = tomllib.loads('[firma]\nforma_prawna = "sp_zoo"\n')
    assert rdzen_modul._FORMY_PRAWNE[cfg["firma"]["forma_prawna"]] == "SPOLKA_ZOO"
    # Każdy kod z mapy musi być dozwolony przez CHECK w migracjach, a nie tylko równy literałowi w kodzie.
    migracje = Path(rdzen_modul.__file__).resolve().parents[2] / "silnik" / "baza" / "migracje"
    tekst_migracji = "".join(p.read_text(encoding="utf-8") for p in sorted(migracje.glob("*.sql")))
    for kod in rdzen_modul._FORMY_PRAWNE.values():
        assert f"'{kod}'" in tekst_migracji, kod


@pytest.mark.parametrize("plik", ("config.toml", "deploy/config-serwer.toml"))
def test_wzorzec_configu_nie_daje_nieznanego_klucza(plik: str, tmp_path: Path) -> None:
    # Wzorce w repo pokazują klucze, które właściciel ma w configu. Każdy musi mieć los, inaczej przeniesienie odmawia.
    korzen = Path(rdzen_modul.__file__).resolve().parents[4]
    konfiguracja = tomllib.loads((korzen / plik).read_text(encoding="utf-8"))
    # Klucze configu trafiają do `ustawienie`, której nie ma w wycinku NOWA_BAZA, więc baza z pełnymi migracjami
    nowa = baza_testowa(tmp_path / "nowa.sqlite")
    cel = Cel(nowa, (), ZEGAR)

    rdzen_modul._ustawienia(Zrodlo(polaczenie=sqlite3.connect(":memory:"), konfiguracja=konfiguracja), cel)

    assert "przeniesienie.nieznany_klucz" not in [o.kod for o in cel.odmowy]
