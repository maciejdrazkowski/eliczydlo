"""Wrażliwość progu zaliczki PIT i przechodzenie przykładów progu po obu zbiorach dopuszczalnych cech (kontrakt FE, pkt 4 i 5).

Dane są fikcyjne, wzorce leżą w katalogu testów. Wartości oczekiwane wpisano z opisu przykładów, nie z kodu.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy
from przyklady.format import KATALOG_WZORCOW, Przyklad, wczytaj_modul
from przyklady.kontrola import braki_wrazliwosci
from przyklady.uruchom import sprawdz
from tests.przyklady.reguly_testowe import PROG_ZALICZKI


def _progi() -> tuple[Przyklad, ...]:
    return tuple(p for p in wczytaj_modul("pit", (KATALOG_WZORCOW,)) if p.id.startswith("pit/prog_zaliczki/"))


def _z_cechami(p: Przyklad, cechy: Cechy) -> Przyklad:
    return replace(
        p,
        cechy={
            "forma": cechy.forma.name,
            "ksiega": cechy.ksiega.name,
            "opodatkowanie": cechy.opodatkowanie.name,
            "vat": cechy.vat.name,
        },
    )


def test_wrazliwosc_progu_nic_nie_zglasza() -> None:
    # Zmiana zmniejszenia o 1 zł i stawki o 0,01 w obie strony wywraca 001, 002 albo 003, więc kontrola nie zgłasza braku.
    assert braki_wrazliwosci(PROG_ZALICZKI, _progi(), zbior.wczytaj()) == ()


@pytest.mark.parametrize(
    "zbior_cech",
    [DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA],
    ids=["firma", "wspolnik"],
)
def test_prog_przechodzi_po_kazdym_dopuszczalnym_zestawie_cech(zbior_cech: tuple[Cechy, ...]) -> None:
    przepisy = zbior.wczytaj()
    for cechy in zbior_cech:
        przyklady = tuple(_z_cechami(p, cechy) for p in _progi())
        for p in przyklady:
            assert sprawdz(p, PROG_ZALICZKI, przepisy) == (), (p.id, cechy)
        assert braki_wrazliwosci(PROG_ZALICZKI, przyklady, przepisy) == (), cechy
