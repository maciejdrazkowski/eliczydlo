"""Usługa transakcji dokumentacji cen transferowych: brak podstawy zwolnienia zapisuje się tak samo jako pusty tekst."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga_dokumentacja_tp as usluga
from eliczydlo.moduly.cit.dane_dokumentacja_tp import DodajTransakcjeTp, RodzajTransakcji, StronaTransakcji
from eliczydlo.silnik.kontekst import Kontekst
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "tp.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return kontekst_testowy(conn)


def _dodaj(k: Kontekst, podstawa: str | None) -> int:
    wynik = usluga.dodaj_transakcje_tp(
        k,
        DodajTransakcjeTp(
            od=date(2026, 1, 1),
            do=date(2026, 12, 31),
            nazwa="Usługa doradcza",
            rodzaj=RodzajTransakcji.USLUGOWA,
            strona=StronaTransakcji.KOSZTOWA,
            kwota=Decimal("1200.00"),
            waluta="PLN",
            dzien_operacji=date(2026, 6, 15),
            powiazany=False,
            raj=None,
            zwolnienie=False,
            podstawa_zwolnienia=podstawa,
        ),
    )
    return wynik.id


@pytest.mark.parametrize("podstawa", [None, ""], ids=["brak", "pusty_tekst"])
def test_transakcja_bez_zwolnienia_zapisuje_brak_podstawy_jako_null(
    k: Kontekst, conn: sqlite3.Connection, podstawa: str | None
) -> None:
    id_transakcji = _dodaj(k, podstawa)
    wiersz = conn.execute(
        "SELECT zwolnienie, podstawa_zwolnienia FROM transakcja_tp WHERE id = ?", (id_transakcji,)
    ).fetchone()
    assert tuple(wiersz) == (0, None)
