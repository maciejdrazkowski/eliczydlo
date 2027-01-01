"""Testy przebiegu starego programu wokół przełączenia (`porownanie.stare`).

Stary program jest tu zastąpiony adapterem, który zapisuje w tymczasowej bazie SQLite
fikcyjne wiersze i zapisuje w dzienniku kolejność wywołań. Dzięki temu test sprawdza
sam układ: które zdarzenie idzie przed kopią, kiedy odpowiadają pytania i czy kopia
zostaje zamrożona w chwili przełączenia.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from porownanie.model import Chwila, Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.stare import OdpowiedzStarego, Stary, przebieg

MODUL = "testowy"
PRZELACZENIE = date(2026, 11, 1)

ZDARZENIE_A = Zdarzenie(1, MODUL, date(2026, 10, 20), "wplata-A", ())
ZDARZENIE_B = Zdarzenie(2, MODUL, date(2026, 10, 31), "wplata-B", ())
# Dzień przełączenia należy już do nowego okresu, więc zdarzenie idzie po kopii.
ZDARZENIE_C = Zdarzenie(3, MODUL, date(2026, 11, 1), "wplata-C", ())
ZDARZENIE_D = Zdarzenie(4, MODUL, date(2026, 11, 5), "wplata-D", ())

PYTANIE_PRZY = Pytanie(
    7, MODUL, date(2026, 10, 31), Chwila.PRZY_PRZELACZENIU, "liczba", (), ("liczba",), ()
)
PYTANIE_KONIEC = Pytanie(
    8, MODUL, date(2026, 11, 30), Chwila.NA_KONCU, "liczba", (), ("liczba",), ()
)


class _StaryFikcyjny:
    """Adapter zapisujący w bazie tymczasowej i pamiętający kolejność wywołań."""

    def __init__(self) -> None:
        self.dziennik: list[str] = []

    def wykonaj(self, s: Srodowisko, z: Zdarzenie) -> None:
        with closing(sqlite3.connect(s.baza)) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO zapis (dzien, operacja) VALUES (?, ?)",
                    (z.dzien.isoformat(), z.operacja),
                )
        self.dziennik.append(f"zdarzenie {z.nr}")

    def odpowiedz(self, s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
        self.dziennik.append(f"pytanie {q.nr}")
        return (Obserwacja("liczba", Rodzaj.LICZBA, str(_liczba_wierszy(s.baza))),)

    def jako_adapter(self) -> Stary:
        return Stary(wykonaj=self.wykonaj, odpowiedz=self.odpowiedz)


def _liczba_wierszy(baza: Path) -> int:
    with closing(sqlite3.connect(baza)) as conn:
        (liczba,) = conn.execute("SELECT COUNT(*) FROM zapis").fetchone()
    return int(liczba)


def _operacje(baza: Path) -> list[str]:
    with closing(sqlite3.connect(baza)) as conn:
        wiersze = conn.execute("SELECT operacja FROM zapis ORDER BY id").fetchall()
    return [str(w[0]) for w in wiersze]


@pytest.fixture
def srodowisko(tmp_path: Path) -> Srodowisko:
    baza = tmp_path / "stara.sqlite3"
    with closing(sqlite3.connect(baza)) as conn:
        with conn:
            conn.execute(
                "CREATE TABLE zapis (id INTEGER PRIMARY KEY, dzien TEXT NOT NULL, "
                "operacja TEXT NOT NULL)"
            )
    return Srodowisko(
        katalog=tmp_path,
        baza=baza,
        config=tmp_path / "config.toml",
        dzien=PRZELACZENIE,
    )


def test_zdarzenia_przed_kopia_pytania_przy_i_koniec_w_kolejnosci(
    srodowisko: Srodowisko, tmp_path: Path
) -> None:
    stary = _StaryFikcyjny()
    kopia = tmp_path / "kopia.sqlite3"

    wynik = przebieg(
        srodowisko,
        PRZELACZENIE,
        (ZDARZENIE_D, ZDARZENIE_C, ZDARZENIE_B, ZDARZENIE_A),
        (PYTANIE_KONIEC, PYTANIE_PRZY),
        stary.jako_adapter(),
        kopia,
    )

    assert stary.dziennik == [
        "zdarzenie 1",
        "zdarzenie 2",
        "pytanie 7",
        "zdarzenie 3",
        "zdarzenie 4",
        "pytanie 8",
    ]
    assert wynik.kopia == kopia
    assert wynik.przy_przelaczeniu == (
        OdpowiedzStarego(PYTANIE_PRZY, (Obserwacja("liczba", Rodzaj.LICZBA, "2"),)),
    )
    assert wynik.na_koncu == (
        OdpowiedzStarego(PYTANIE_KONIEC, (Obserwacja("liczba", Rodzaj.LICZBA, "4"),)),
    )


def test_kopia_ma_tylko_zdarzenia_sprzed_przelaczenia(
    srodowisko: Srodowisko, tmp_path: Path
) -> None:
    stary = _StaryFikcyjny()
    kopia = tmp_path / "kopia.sqlite3"

    przebieg(
        srodowisko,
        PRZELACZENIE,
        (ZDARZENIE_A, ZDARZENIE_B, ZDARZENIE_C, ZDARZENIE_D),
        (PYTANIE_PRZY, PYTANIE_KONIEC),
        stary.jako_adapter(),
        kopia,
    )

    # Kopia zamrożona w chwili przełączenia: zdarzenia C i D jej nie dotykają.
    assert _operacje(kopia) == ["wplata-A", "wplata-B"]
    assert _operacje(srodowisko.baza) == ["wplata-A", "wplata-B", "wplata-C", "wplata-D"]


def test_bez_pytan_zdarzenia_sa_zapisane_a_odpowiedzi_puste(
    srodowisko: Srodowisko, tmp_path: Path
) -> None:
    stary = _StaryFikcyjny()
    kopia = tmp_path / "kopia.sqlite3"

    wynik = przebieg(
        srodowisko,
        PRZELACZENIE,
        (ZDARZENIE_A, ZDARZENIE_D),
        (),
        stary.jako_adapter(),
        kopia,
    )

    assert wynik.przy_przelaczeniu == ()
    assert wynik.na_koncu == ()
    assert stary.dziennik == ["zdarzenie 1", "zdarzenie 4"]
    assert _operacje(kopia) == ["wplata-A"]


def test_istniejaca_kopia_to_odmowa_przed_zapisem(
    srodowisko: Srodowisko, tmp_path: Path
) -> None:
    stary = _StaryFikcyjny()
    kopia = tmp_path / "kopia.sqlite3"
    kopia.write_bytes(b"cudza kopia")

    with pytest.raises(FileExistsError):
        przebieg(
            srodowisko,
            PRZELACZENIE,
            (ZDARZENIE_A,),
            (PYTANIE_PRZY,),
            stary.jako_adapter(),
            kopia,
        )

    # Odmowa idzie przed pierwszym wywołaniem starego programu, więc baza nie ma nic nowego.
    assert stary.dziennik == []
    assert _operacje(srodowisko.baza) == []
    assert kopia.read_bytes() == b"cudza kopia"
