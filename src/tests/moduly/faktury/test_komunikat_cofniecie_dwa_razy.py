"""Cofnięcie już cofniętego komunikatu KSeF: odmowa modułu zamiast surowego błędu bazy.

Dane są fikcyjne. Komunikat i jego cofnięcie zapisuje usługa komunikatów, tak jak w pozostałych testach modułu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_komunikaty as usluga
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu
from eliczydlo.moduly.faktury.usluga_komunikaty import CofnijKomunikat, DodajKomunikat
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "komunikaty.sqlite")
    yield polaczenie
    polaczenie.close()


def test_drugie_cofniecie_daje_odmowe_modulu_z_polskim_komunikatem(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))
    usluga.cofnij(k, CofnijKomunikat(wynik.id, "Pomyłka w dacie"))

    with pytest.raises(Odmowa) as wyjatek:
        usluga.cofnij(k, CofnijKomunikat(wynik.id, "Drugi raz"))

    assert wyjatek.value.kod == "faktury.komunikat_juz_cofniety"
    assert wyjatek.value.komunikat == "Ten komunikat jest już cofnięty."
    assert wyjatek.value.pole == "komunikat_id"


def test_drugie_cofniecie_nie_dopisuje_wiersza_do_dziennika_komunikatow(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))
    usluga.cofnij(k, CofnijKomunikat(wynik.id, "Pomyłka w dacie"))

    with pytest.raises(Odmowa):
        usluga.cofnij(k, CofnijKomunikat(wynik.id, "Drugi raz"))

    # Komunikat i jedno cofnięcie, nic więcej.
    liczba = conn.execute("SELECT COUNT(*) FROM ksef_komunikat").fetchone()
    assert liczba is not None
    assert liczba[0] == 2
