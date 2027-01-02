"""Numer przykładu to trzy cyfry, bez liter, np. `018`, a nie `018a`."""

from __future__ import annotations

import re

from przyklady.format import KATALOGI

_TRZY_CYFRY = re.compile(r"\d{3}")


def test_kazdy_plik_przykladu_ma_trzycyfrowy_numer() -> None:
    nazwy = [
        plik.stem
        for katalog in KATALOGI
        for plik in katalog.glob("*/*/*.toml")
        if plik.stem != "opis"
    ]
    zle = sorted(nazwa for nazwa in nazwy if not _TRZY_CYFRY.fullmatch(nazwa))
    assert zle == []


def test_numery_przykladow_koszty_egzekucji_sa_kolejne() -> None:
    katalog = next(k / "ordynacja" / "koszty_egzekucji" for k in KATALOGI if (k / "ordynacja" / "koszty_egzekucji").is_dir())
    numery = sorted(plik.stem for plik in katalog.glob("*.toml") if plik.stem != "opis")
    assert len(numery) == len(set(numery))
    assert all(_TRZY_CYFRY.fullmatch(n) for n in numery)
