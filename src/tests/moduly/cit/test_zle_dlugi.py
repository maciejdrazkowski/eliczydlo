"""Podział kwoty odliczonej w uldze na złe długi: kolejność grup i przelew nadwyżki między źródłami (ust. 1a)."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow
from eliczydlo.moduly.cit.usluga_zle_dlugi import podziel_odliczenie, rozloz_odliczenie


def test_podzial_u5_najpierw_starsza_reszta() -> None:
    # Reszty 3 000 z 2024 i 3 000 z 2025, odliczone 4 000: najpierw 2024, zostaje 2 000 z 2025.
    assert podziel_odliczenie(400_000, (300_000, 300_000)) == (300_000, 100_000)


def test_podzial_u2_powrot_dluznika_przed_biezacym() -> None:
    # Podstawa 10 000, zmniejszenie 6 000, powrót dłużnika 6 000: odliczone 10 000 daje powrót 6 000 i bieżące 4 000.
    assert podziel_odliczenie(1_000_000, (600_000, 600_000)) == (600_000, 400_000)


def test_podzial_nie_przydziela_ponad_kwoty_grup() -> None:
    # Odliczona suma większa od kwot grup nie tworzy przydziału ponad pojemność.
    assert podziel_odliczenie(900_000, (300_000, 200_000)) == (300_000, 200_000)


def test_rozlozenie_nadwyzki_inne_przechodzi_na_kapitalowe() -> None:
    # Ust. 1a: INNE odlicza 50 000, ale ma tylko 30 000 pozycji. Nadwyżka 20 000 idzie na pozycje KAPITALOWE.
    wynik = rozloz_odliczenie(
        {ZrodloPrzychodow.INNE: 5_000_000, ZrodloPrzychodow.KAPITALOWE: 0},
        {ZrodloPrzychodow.INNE: 3_000_000, ZrodloPrzychodow.KAPITALOWE: 4_000_000},
    )
    assert wynik == {ZrodloPrzychodow.INNE: 3_000_000, ZrodloPrzychodow.KAPITALOWE: 2_000_000}


def test_rozlozenie_bez_nadwyzki_zostaje_przy_swoim_zrodle() -> None:
    # Każde źródło mieści swoją kwotę w swoich pozycjach, więc nic nie przechodzi.
    wynik = rozloz_odliczenie(
        {ZrodloPrzychodow.INNE: 1_000_000, ZrodloPrzychodow.KAPITALOWE: 500_000},
        {ZrodloPrzychodow.INNE: 2_000_000, ZrodloPrzychodow.KAPITALOWE: 800_000},
    )
    assert wynik == {ZrodloPrzychodow.INNE: 1_000_000, ZrodloPrzychodow.KAPITALOWE: 500_000}
