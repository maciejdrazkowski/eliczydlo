"""Trzy stany warunku i wyjście: `uslugi.sytuacje.warunki`.

Warunek ma stan „spełniony”, „niespełniony” albo „nie wiadomo”. Wyjście, które zawiera warunek oceniany
przez urząd, daje „zalezy_od_urzedu”, a nie „mozliwe”. Karta B01 jest wczytywana z pliku wydania.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi.sytuacje import warunki as sw
from eliczydlo.uslugi.sytuacje import wyliczenia as sl

_BRAK = sw.Fakt(None, "brak", "Nie odpowiedziałeś na to pytanie.")


def _fakty(**wartosci: str | None) -> dict[str, sw.Fakt]:
    return {nazwa: sw.Fakt(wartosc, "czlowiek", "Podał człowiek.") for nazwa, wartosc in wartosci.items()}


def _wyniki(karta: ks.Karta, fakty: dict[str, sw.Fakt]):
    return {
        wyjscie.kod: tuple(sw.ocen_warunek(warunek, fakty.get(warunek.fakt, _BRAK)) for warunek in wyjscie.warunki)
        for wyjscie in karta.wyjscia
    }


def test_zbiory_faktow_i_liczen_zgodne_z_karta():
    assert set(sw.FAKTY) == ks.FAKTY_PROGRAMU
    assert set(sl.LICZYDLA) == ks.RODZAJE_LICZEN


def test_b01_wyjscie_1_zalezy_od_urzedu_a_wyjscie_2_nie_teraz():
    karta = ks.karta("B01")
    fakty = _fakty(**{"urzad_pisal": "nie", "moze_zaplacic": "calosc", "b01.w1.3": "tak"})
    fakty["forma_firmy"] = sw.Fakt("jdg_kpir", "program", "Z profilu.")
    wyniki = _wyniki(karta, fakty)

    assert sw.ocen_wyjscie(wyniki["w1"]) == "zalezy_od_urzedu"
    assert sw.ocen_wyjscie(wyniki["w6"]) == "nie_teraz"


def test_nie_wiem_na_pierwsze_pytanie_daje_sprawdz():
    karta = ks.karta("B01")
    wyniki = _wyniki(karta, _fakty(**{"urzad_pisal": None}))

    assert sw.ocen_wyjscie(wyniki["w1"]) == "sprawdz"


def test_warunek_urzedu_zawsze_nie_wiadomo_z_zrodlem_urzad():
    warunek = ks.karta("B01").wyjscia[0].warunki[0]
    wynik = sw.ocen_warunek(warunek, sw.Fakt("nie", "czlowiek", "Podał człowiek."))

    assert wynik.stan == "nie_wiadomo"
    assert wynik.skad == "Ocenia urząd."


def test_pytania_pomijaja_odpowiedziane_i_nie_wiem_i_sa_najwyzej_trzy():
    karta = ks.karta("B01")
    wyniki = _wyniki(karta, _fakty(**{"urzad_pisal": "nie_wiem"}))

    pytania = sw.pytania_do_zadania(karta, wyniki, {"urzad_pisal": "nie_wiem"}, frozenset())

    assert len(pytania) <= 3
    assert all(pytanie.fakt != "urzad_pisal" for pytanie in pytania)
    assert all(pytanie.fakt in {p.fakt for p in karta.pytania} for pytanie in pytania)


def _stan_z_postepowaniami(postepowania, dzisiaj: date):
    return SimpleNamespace(postepowania=postepowania, dzisiaj=dzisiaj)


def test_kontrola_trwa_pusty_rejestr_to_pytanie_nie_nie():
    """Uwaga 16: pusty rejestr postępowań to brak wiedzy, więc fakt bez wartości i pytanie do człowieka."""
    fakt = sw._kontrola_trwa(_stan_z_postepowaniami([], date(2026, 12, 23)), SimpleNamespace())

    assert fakt.wartosc is None


def test_kontrola_trwa_liczy_sie_na_dzisiaj_a_nie_na_koniec_okresu():
    """Uwaga 16: kontrola wszczęta w listopadzie i trwająca dziś jest „tak”, choć za październik by jej nie było."""
    wpis = SimpleNamespace(data_wszczecia=date(2026, 11, 10), data_zakonczenia=None)

    fakt = sw._kontrola_trwa(_stan_z_postepowaniami([wpis], date(2026, 12, 23)), SimpleNamespace())

    assert fakt.wartosc == "tak"


def test_kontrola_zakonczona_przed_dzisiaj_to_nie():
    wpis = SimpleNamespace(data_wszczecia=date(2026, 10, 1), data_zakonczenia=date(2026, 12, 1))

    fakt = sw._kontrola_trwa(_stan_z_postepowaniami([wpis], date(2026, 12, 23)), SimpleNamespace())

    assert fakt.wartosc == "nie"
