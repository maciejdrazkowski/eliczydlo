"""Tabele odpowiedzi, decyzji i dowodów karty doradcy: ograniczenia i wyzwalacze z migracji 0025.

Dane są fikcyjne. Przypadki 4-01 do 4-07 pochodzą z przykładów kroku N15-1-4.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from importlib import resources
from pathlib import Path

import pytest

from eliczydlo.moduly.doradca.baza_karty import RodzajDecyzji
from eliczydlo.silnik.baza.klasy import TABELE
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz
from tests.atrapy.kontekst import baza_testowa

KARTA = "B01"
KLUCZ = "JPK_V7M:2026-10"
KOD_STANU = "0" * 16
UTWORZONO = "2027-01-02T11:00:00.000Z"
NOWE_TABELE = ("doradca_odpowiedz", "doradca_decyzja", "doradca_dowod")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "karta.sqlite")
    yield polaczenie
    polaczenie.close()


def _plik(conn: sqlite3.Connection, klucz: str = "0123456789abcdef0123456789abcdef") -> int:
    kursor = conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, utworzono) VALUES (?, ?, ?, ?, ?)",
        (klucz, "wyciag.pdf", "application/pdf", "wyciag.pdf", UTWORZONO),
    )
    return int(kursor.lastrowid or 0)


def _decyzja(
    conn: sqlite3.Connection,
    *,
    nr: int = 1,
    rodzaj: RodzajDecyzji = RodzajDecyzji.WYBRANE,
    wyjscie: str | None = "W1",
    przypomnij_od: str | None = None,
    kod_stanu: str = KOD_STANU,
) -> int:
    kursor = conn.execute(
        "INSERT INTO doradca_decyzja (karta, klucz, nr, rodzaj, wyjscie, przypomnij_od, kod_stanu, obraz, utworzono)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?)",
        (KARTA, KLUCZ, nr, rodzaj, wyjscie, przypomnij_od, kod_stanu, UTWORZONO),
    )
    return int(kursor.lastrowid or 0)


def _odpowiedz(conn: sqlite3.Connection) -> int:
    kursor = conn.execute(
        "INSERT INTO doradca_odpowiedz (karta, klucz, fakt, wartosc, utworzono) VALUES (?, ?, ?, ?, ?)",
        (KARTA, KLUCZ, "przychod", "250000", UTWORZONO),
    )
    return int(kursor.lastrowid or 0)


def _dowod(
    conn: sqlite3.Connection,
    decyzja_id: int,
    plik_id: int,
    *,
    cofa_id: int | None = None,
    powod_cofniecia: str | None = None,
) -> int:
    kursor = conn.execute(
        "INSERT INTO doradca_dowod (decyzja_id, dowod, plik_id, utworzono, cofa_id, powod_cofniecia)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (decyzja_id, "d1", plik_id, UTWORZONO, cofa_id, powod_cofniecia),
    )
    return int(kursor.lastrowid or 0)


def _wiersze_tabele() -> list[list[str]]:
    # Czytamy przez pakiet, tak jak program po instalacji, a nie przez ścieżkę względem testu.
    tekst = resources.files("eliczydlo.silnik.baza").joinpath("tabele.tsv").read_text(encoding="utf-8")
    pierwsza, *reszta = tekst.splitlines()
    assert pierwsza == "tabela|klasa|tworzy"
    return [wiersz.split("|") for wiersz in reszta]


def test_przyklad_4_01_druga_decyzja_z_tym_samym_nr_odrzucona(conn: sqlite3.Connection) -> None:
    _decyzja(conn, nr=1)
    with pytest.raises(sqlite3.IntegrityError, match="baza.podmiana"):
        _decyzja(conn, nr=1)


def test_przyklad_4_02_wybrane_bez_wyjscia_i_nie_dotyczy_z_wyjsciem_odrzucone(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _decyzja(conn, rodzaj=RodzajDecyzji.WYBRANE, wyjscie=None)
    with pytest.raises(sqlite3.IntegrityError):
        _decyzja(conn, rodzaj=RodzajDecyzji.NIE_DOTYCZY, wyjscie="W1")


def test_przyklad_4_03_odlozone_bez_daty_i_z_data_2026_02_30_odrzucone(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _decyzja(conn, rodzaj=RodzajDecyzji.ODLOZONE, wyjscie=None, przypomnij_od=None)
    with pytest.raises(sqlite3.IntegrityError):
        _decyzja(
            conn,
            rodzaj=RodzajDecyzji.ODLOZONE,
            wyjscie=None,
            przypomnij_od="2026-02-30",
        )
    # Kontrola dodatnia: poprawna data tego samego rodzaju przechodzi.
    _decyzja(
        conn,
        rodzaj=RodzajDecyzji.ODLOZONE,
        wyjscie=None,
        przypomnij_od="2026-02-28",
    )


def test_przyklad_4_04_zmiana_i_usuniecie_odpowiedzi_i_decyzji_przerwane(
    conn: sqlite3.Connection,
) -> None:
    odpowiedz_id = _odpowiedz(conn)
    decyzja_id = _decyzja(conn)
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_niezmienny"):
        conn.execute("UPDATE doradca_odpowiedz SET wartosc = '1' WHERE id = ?", (odpowiedz_id,))
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM doradca_odpowiedz WHERE id = ?", (odpowiedz_id,))
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_niezmienny"):
        conn.execute("UPDATE doradca_decyzja SET uzasadnienie = 'x' WHERE id = ?", (decyzja_id,))
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM doradca_decyzja WHERE id = ?", (decyzja_id,))


def test_przyklad_4_05_ten_sam_dowod_dwa_razy_odrzucony_a_po_cofnieciu_przyjety(
    conn: sqlite3.Connection,
) -> None:
    plik_id = _plik(conn)
    decyzja_id = _decyzja(conn)
    pierwszy = _dowod(conn, decyzja_id, plik_id)
    with pytest.raises(sqlite3.IntegrityError, match="baza.jest_czynny"):
        _dowod(conn, decyzja_id, plik_id)
    _dowod(conn, decyzja_id, plik_id, cofa_id=pierwszy, powod_cofniecia="Zły plik.")
    _dowod(conn, decyzja_id, plik_id)


def test_przyklad_4_06_kod_stanu_o_15_znakach_odrzucony(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _decyzja(conn, kod_stanu="0" * 15)
    # Kontrola dodatnia: kod o 16 znakach przechodzi.
    _decyzja(conn, kod_stanu="0" * 16)


def test_przyklad_4_07_spis_ma_trzy_nowe_wpisy_zgodne_z_klasa_w_tabele(
    conn: sqlite3.Connection,
) -> None:
    wiersze = [wiersz for wiersz in _wiersze_tabele() if wiersz[0] in NOWE_TABELE]
    assert {wiersz[0]: (wiersz[1], wiersz[2]) for wiersz in wiersze} == {
        "doradca_odpowiedz": ("DZIENNIK", "doradca"),
        "doradca_decyzja": ("DZIENNIK", "doradca"),
        "doradca_dowod": ("DECYZJA", "doradca"),
    }
    for tabela in NOWE_TABELE:
        assert TABELE[tabela].klasa.name == {wiersz[0]: wiersz[1] for wiersz in wiersze}[tabela]
        assert TABELE[tabela].tworzy == "doradca"


def test_migracja_0025_przechodzi_na_pustej_bazie_i_kontrola_schematu_jest_zgodna(
    conn: sqlite3.Connection,
) -> None:
    tabele = {str(w[0]) for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(NOWE_TABELE) <= tabele
    assert not [uwaga for uwaga in sprawdz(conn) if any(t in uwaga for t in NOWE_TABELE)]
