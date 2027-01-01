"""Kroki terminu i dni wolne przykładu PIT są porównywane ze śladem i z kalendarzem (kontrakt FE, krok FE-2a).

Przykład jest z wzorców w katalogu testów. Zmiana wyniku kroku albo dnia wolnego jest robiona na kopii
w pamięci, a oczekiwany komunikat jest pisany ręcznie.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from eliczydlo.przepisy import zbior
from przyklady.format import KATALOG_WZORCOW, Przyklad, wczytaj_modul
from przyklady.uruchom import sprawdz
from tests.przyklady.reguly_testowe import TERMIN_ZALICZKI


def _przyklad() -> Przyklad:
    return next(p for p in wczytaj_modul("pit", (KATALOG_WZORCOW,)) if p.id == "pit/termin_zaliczki_miesiecznej/001")


@pytest.mark.parametrize("krok", ["termin.ustawowy", "termin"])
def test_krok_terminu_rozny_od_zapisu_jest_bledem(krok: str) -> None:
    p = _przyklad()
    assert any(k.krok == krok for k in p.rachunek), krok
    zapis = next(k.wynik for k in p.rachunek if k.krok == krok) + timedelta(days=1)
    zmieniony = replace(
        p,
        rachunek=tuple(replace(k, wynik=zapis) if k.krok == krok else k for k in p.rachunek),
    )
    bledy = sprawdz(zmieniony, TERMIN_ZALICZKI, zbior.wczytaj())
    assert any(b.startswith(f"{p.id}: krok {krok} daje ") and f"zapis {zapis.isoformat()}" in b for b in bledy), bledy


def test_dzien_wolny_spoza_kalendarza_jest_bledem() -> None:
    p = replace(_przyklad(), dni_wolne=(date(2027, 6, 21),))
    bledy = sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj())
    assert any("2027-06-21 nie jest świętem z kalendarza" in b for b in bledy), bledy


def test_dzien_wolny_z_kalendarza_nie_jest_bledem() -> None:
    p = replace(_przyklad(), dni_wolne=(date(2027, 1, 1),))
    bledy = sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj())
    assert not any("nie jest świętem" in b for b in bledy), bledy
