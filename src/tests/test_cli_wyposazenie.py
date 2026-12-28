"""`wyposazenie dodaj` i `wyposazenie lista` z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel. Podmiot zakładany procedurą startu (jak w teście bramy
rodzaju księgi), bo polecenie stoi pod bramą KPiR i pyta o
`forma_prawna`.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_PELNE = (
    "--data-nabycia", "2026-09-10",
    "--data-przyjecia", "2026-09-12",
    "--dowod", "FV 17/09/2026",
    "--nazwa", "Monitor 27 cali",
    "--cena", "899,00",
)


def _podmiot(katalog: Path, forma: str) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna=forma,
    )


@pytest.fixture
def jdg(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return _podmiot(tmp_path / "jdg", "jdg")


def _uruchom(podmiot: inicjacja.WynikZalozenia, *argv: str) -> int:
    return main(["--config", str(podmiot.plik_config), *argv])


def _licz(podmiot: inicjacja.WynikZalozenia) -> int:
    conn: sqlite3.Connection = db.polacz(podmiot.sciezka_bazy)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM wyposazenie").fetchone()[0])
    finally:
        conn.close()


def test_dodanie_i_lista(jdg, capsys) -> None:
    assert _uruchom(jdg, "wyposazenie", "dodaj", *_PELNE, "--uwagi", "biuro") == 0
    assert "pozycję 1: Monitor 27 cali" in capsys.readouterr().out

    assert _uruchom(jdg, "wyposazenie", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "1. Monitor 27 cali — 899.00 zł" in wyjscie
    assert "nabyto 2026-09-10, przyjęto 2026-09-12, dowód zakupu FV 17/09/2026" in wyjscie
    assert "uwagi: biuro" in wyjscie
    assert _licz(jdg) == 1


def test_lista_pustej_ewidencji(jdg, capsys) -> None:
    assert _uruchom(jdg, "wyposazenie", "lista") == 0
    assert "Ewidencja wyposażenia jest pusta." in capsys.readouterr().out


def test_odmowa_bez_daty_przyjecia(jdg, capsys) -> None:
    """Kryterium odbioru 2.4: brak daty przyjęcia to kod 1, komunikat z
    nazwą flagi i ZERO wierszy — żadnej daty domyślnej."""
    bez_daty = [a for a in _PELNE]
    i = bez_daty.index("--data-przyjecia")
    del bez_daty[i : i + 2]

    kod = _uruchom(jdg, "wyposazenie", "dodaj", *bez_daty)

    assert kod == 1
    blad = capsys.readouterr().err
    assert "data przyjęcia" in blad
    assert "--data-przyjecia" in blad
    assert "Traceback" not in blad
    assert _licz(jdg) == 0


def test_spolka_dostaje_odmowe_przed_otwarciem_bazy(tmp_path, capsys) -> None:
    spolka = _podmiot(tmp_path / "spolka", "sp_zoo")

    kod = _uruchom(spolka, "wyposazenie", "dodaj", *_PELNE)

    assert kod != 0
    wydruk = capsys.readouterr().out
    assert "sp_zoo" in wydruk
    assert "Traceback" not in wydruk
    assert _licz(spolka) == 0


def test_spolka_cywilna_dostaje_ewidencje_wyposazenia(tmp_path, capsys) -> None:
    # Spółka cywilna prowadzi KPiR, a PIT za nią płacą wspólnicy. Brama PIT odmawia jej więc bez sensu;
    # wyposażenie wymaga tylko księgi podatkowej, czyli KPiR.
    cywilna = _podmiot(tmp_path / "cywilna", "sp_cywilna")

    assert _uruchom(cywilna, "wyposazenie", "dodaj", *_PELNE) == 0
    assert _licz(cywilna) == 1
    assert _uruchom(cywilna, "wyposazenie", "lista") == 0
    assert "Monitor 27 cali" in capsys.readouterr().out


def test_lista_pokazuje_id_potrzebne_do_likwidacji(jdg, capsys) -> None:
    """Numer `id` z listy to ten, który przyjmuje `wyposazenie zlikwiduj --id`. Bez niego pozycji nie da się wskazać.

    Stary kod wypisywał lp i nazwę, bez `id`, więc asercja „    id 1, nabyto” nie przechodzi."""
    assert _uruchom(jdg, "wyposazenie", "dodaj", *_PELNE) == 0
    capsys.readouterr()
    assert _uruchom(jdg, "wyposazenie", "lista") == 0
    assert "    id 1, nabyto 2026-09-10" in capsys.readouterr().out


def test_zlikwiduj_zapisuje_date_i_przyczyne_w_wierszu(jdg, capsys) -> None:
    """`wyposazenie zlikwiduj --id 1 --data ... --przyczyna ...` zapisuje likwidację; wiersz zostaje.

    Pokrycie polecenia z wiersza poleceń: na kodzie z tego samego kroku przechodzi, bo CLI powstało wcześniej.
    Asercja na zapisie w bazie odpowiada za to, czy likwidacja doszła do wiersza."""
    assert _uruchom(jdg, "wyposazenie", "dodaj", *_PELNE) == 0
    capsys.readouterr()
    assert (
        _uruchom(jdg, "wyposazenie", "zlikwiduj", "--id", "1", "--data", "2026-09-30", "--przyczyna", "zużycie") == 0
    )
    assert "Zlikwidowano wyposażenie 1: Monitor 27 cali od 2026-09-30" in capsys.readouterr().out
    conn: sqlite3.Connection = db.polacz(jdg.sciezka_bazy)
    try:
        wiersz = conn.execute("SELECT data_likwidacji, przyczyna_likwidacji FROM wyposazenie").fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("2026-09-30", "zużycie")
    assert _licz(jdg) == 1
