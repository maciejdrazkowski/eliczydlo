"""Ekran O programie w usłudze: rozmiar bazy, folder logów, zasada serwera i odmowa brakującego folderu. Dane fikcyjne.

Wartości G1 do G8 są z opisu kroku N14-1-16, nie z funkcji, którą test sprawdza.
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.moduly.rdzen.dane_o_programie import PokazOProgramie
from eliczydlo.moduly.rdzen.usluga_o_programie import katalog_logow, katalog_miejsca, miejsce_bazy, o_programie
from eliczydlo.okno import wybor
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import kontekst_testowy

ZRODLO_SERWER = "systemd-credentials"
ZRODLO_LOKALNE = "secret-service"


def _baza_rozmiaru_4096(katalog: Path) -> sqlite3.Connection:
    # Po VACUUM pusta baza ma jedną stronę, czyli 4096 bajtów, więc rozmiar z opisu to liczba z pliku
    sciezka = katalog / "eliczydlo.sqlite"
    conn = sqlite3.connect(sciezka)
    conn.execute("CREATE TABLE tymczasowa(x)")
    conn.execute("DROP TABLE tymczasowa")
    conn.commit()
    conn.execute("VACUUM")
    conn.commit()
    return conn


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = _baza_rozmiaru_4096(tmp_path)
    yield polaczenie
    polaczenie.close()


def _config(katalog: Path, zrodlo: str | None = ZRODLO_LOKALNE, dodatek: str = "") -> Path:
    tresc = '[firma]\nnazwa = "Firma testowa"\n'
    if zrodlo is not None:
        tresc += f'\n[sekrety]\nzrodlo = "{zrodlo}"\n'
    tresc += dodatek
    plik = katalog / "config.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _k(conn: sqlite3.Connection, config: Path) -> Kontekst:
    return replace(kontekst_testowy(conn), config=config)


def test_wersja_to_wersja_programu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    wynik = o_programie(_k(conn, _config(tmp_path)), PokazOProgramie())
    assert wynik.wersja == eliczydlo.__version__
    assert wynik.plik_ustawien == str(tmp_path / "config.toml")
    assert wynik.baza == str(tmp_path / "eliczydlo.sqlite")
    assert wynik.katalog_danych == str(tmp_path)


def test_g1_baza_4096_bez_wal_daje_rozmiar_4096(conn: sqlite3.Connection, tmp_path: Path) -> None:
    assert miejsce_bazy(_k(conn, _config(tmp_path))).rozmiar == 4096


def test_g1_baza_z_wal_1024_daje_rozmiar_5120(conn: sqlite3.Connection, tmp_path: Path) -> None:
    (tmp_path / "eliczydlo.sqlite-wal").write_bytes(b"\0" * 1024)
    k = _k(conn, _config(tmp_path))
    assert miejsce_bazy(k).rozmiar == 5120
    assert o_programie(k, PokazOProgramie()).rozmiar_bazy == 5120


def test_g2_zrodlo_lokalne_daje_otwieranie_folderu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    assert o_programie(_k(conn, _config(tmp_path, ZRODLO_LOKALNE)), PokazOProgramie()).mozna_otworzyc is True


def test_g2_zrodlo_systemd_daje_sam_tekst(conn: sqlite3.Connection, tmp_path: Path) -> None:
    wynik = o_programie(_k(conn, _config(tmp_path, ZRODLO_SERWER)), PokazOProgramie())
    assert wynik.mozna_otworzyc is False
    assert wynik.katalog_logow == "dziennik systemowy (journalctl)"


def test_g3_haslo_i_klucz_z_configu_nie_trafiaja_do_wyniku(conn: sqlite3.Connection, tmp_path: Path) -> None:
    dodatek = '\n[sekrety.dane]\nhaslo = "TAJNE-haslo-123"\nklucz = "TAJNY-klucz-456"\n'
    wynik = o_programie(_k(conn, _config(tmp_path, ZRODLO_LOKALNE, dodatek)), PokazOProgramie())
    tekst = repr(wynik)
    assert "TAJNE-haslo-123" not in tekst
    assert "TAJNY-klucz-456" not in tekst


def test_g4_linux_bez_xdg_state_home_rozwija_domowy() -> None:
    assert katalog_logow("linux", {"HOME": "/dom"}) == Path("/dom/.local/state/eliczydlo")


def test_g4_linux_z_xdg_state_home() -> None:
    assert katalog_logow("linux", {"HOME": "/dom", "XDG_STATE_HOME": "/x"}) == Path("/x/eliczydlo")


def test_g4_zgodny_z_funkcja_okna() -> None:
    srodowisko = {"XDG_STATE_HOME": "/x"}
    assert katalog_logow("linux", srodowisko) == wybor.katalog_stanu(srodowisko, "linux")


def test_g5_windows_z_localappdata() -> None:
    katalog = katalog_logow("win32", {"LOCALAPPDATA": "C:\\L"})
    assert str(katalog).replace("/", "\\") == "C:\\L\\eliczydlo-okno"


def test_g5_zgodny_z_funkcja_okna() -> None:
    srodowisko = {"LOCALAPPDATA": "C:\\L"}
    assert katalog_logow("win32", srodowisko) == wybor.katalog_stanu(srodowisko, "win32")


@pytest.mark.skipif(sys.platform == "win32", reason="Ścieżka folderu logów z XDG_STATE_HOME dotyczy Linuksa")
def test_g8_brak_folderu_logow_to_katalog_brak(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "nie-ma-takiego"))
    with pytest.raises(Odmowa) as blad:
        katalog_miejsca(_k(conn, _config(tmp_path)), "logi")
    assert blad.value.kod == "rdzen.katalog_brak"


def test_katalog_dane_i_ustawienia_istnieja(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _k(conn, _config(tmp_path))
    assert katalog_miejsca(k, "dane") == tmp_path
    assert katalog_miejsca(k, "ustawienia") == tmp_path


def test_nieznane_miejsce_to_blad_programu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        katalog_miejsca(_k(conn, _config(tmp_path)), "etc")


