"""Odczyt danych stawek ryczałtu: wartości z opisu kroku N02-1-1 w dniach 2025-01-01, 2026-12-31 i 2027-01-01.

Oczekiwane wartości przepisano z opisu kroku. Nie liczy się ich odczytem z programu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa

ZBIOR = wczytaj()

DNI = (date(2025, 1, 1), date(2026, 12, 31), date(2027, 1, 1))
NIE_OBOWIAZUJE = "przepisy.nie_obowiazuje"

# Stawki obowiązujące przed 2027 rokiem czytają się od początku danych. Stawki wprowadzone od 2027-01-01 odmawiają przed tą datą.
WARTOSCI: tuple[tuple[str, tuple[Decimal | str, Decimal | str, Decimal | str]], ...] = (
    ("ryczalt.stawka_1", (Decimal("0.17"), Decimal("0.17"), Decimal("0.17"))),
    ("ryczalt.stawka_1b", (NIE_OBOWIAZUJE, NIE_OBOWIAZUJE, Decimal("0.17"))),
    ("ryczalt.stawka_2", (Decimal("0.15"), Decimal("0.15"), Decimal("0.15"))),
    ("ryczalt.stawka_2a", (Decimal("0.14"), Decimal("0.14"), Decimal("0.14"))),
    ("ryczalt.stawka_2b", (Decimal("0.12"), Decimal("0.12"), Decimal("0.12"))),
    ("ryczalt.stawka_3", (Decimal("0.10"), Decimal("0.10"), Decimal("0.10"))),
    ("ryczalt.stawka_5", (Decimal("0.085"), Decimal("0.085"), Decimal("0.085"))),
    ("ryczalt.stawka_6", (Decimal("0.055"), Decimal("0.055"), Decimal("0.055"))),
    ("ryczalt.stawka_7", (Decimal("0.03"), Decimal("0.03"), Decimal("0.03"))),
    ("ryczalt.stawka_8", (Decimal("0.02"), Decimal("0.02"), Decimal("0.02"))),
    ("ryczalt.stawka_zbycia_praw", (Decimal("0.10"), Decimal("0.10"), Decimal("0.10"))),
    ("ryczalt.punkt4_limit", (Decimal("100000"), Decimal("100000"), Decimal("100000"))),
    ("ryczalt.punkt4_limit_malzonkow", (Decimal("200000"), Decimal("200000"), Decimal("200000"))),
    ("ryczalt.punkt4_stawka", (Decimal("0.085"), Decimal("0.085"), Decimal("0.085"))),
    ("ryczalt.punkt4_stawka_nadwyzki", (Decimal("0.125"), Decimal("0.125"), Decimal("0.125"))),
    ("ryczalt.punkt4_stawka_powiazany", (NIE_OBOWIAZUJE, NIE_OBOWIAZUJE, Decimal("0.15"))),
)

# Okresy: przy `obowiazuje` odpowiada to, czy przepis obowiązuje w danym dniu.
OKRESY: tuple[tuple[str, tuple[bool, bool, bool]], ...] = (
    ("ryczalt.punkt4_powiazany", (False, False, True)),
    ("ryczalt.pkwiu_2015", (True, True, True)),
)


@pytest.mark.parametrize(
    ("klucz", "dzien", "oczekiwana"),
    [(klucz, dzien, oczekiwana) for klucz, wartosci in WARTOSCI for dzien, oczekiwana in zip(DNI, wartosci)],
)
def test_stawka_czyta_sie_albo_odmawia_zgodnie_z_opisem(
    klucz: str, dzien: date, oczekiwana: Decimal | str
) -> None:
    if isinstance(oczekiwana, str):
        with pytest.raises(Odmowa) as blad:
            ZBIOR.wartosc(klucz, dzien)
        assert blad.value.kod == oczekiwana
    else:
        assert ZBIOR.wartosc(klucz, dzien).wartosc == oczekiwana


@pytest.mark.parametrize(
    ("klucz", "dzien", "oczekiwany"),
    [(klucz, dzien, oczekiwany) for klucz, wartosci in OKRESY for dzien, oczekiwany in zip(DNI, wartosci)],
)
def test_okres_obowiazuje_zgodnie_z_opisem(klucz: str, dzien: date, oczekiwany: bool) -> None:
    assert ZBIOR.obowiazuje(klucz, dzien).obowiazuje is oczekiwany


def test_stawka_1b_w_2026_roku_odmawia_nie_obowiazuje() -> None:
    with pytest.raises(Odmowa) as blad:
        ZBIOR.wartosc("ryczalt.stawka_1b", date(2026, 6, 1))
    assert blad.value.kod == NIE_OBOWIAZUJE
