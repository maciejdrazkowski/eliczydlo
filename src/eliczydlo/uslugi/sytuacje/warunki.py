"""Warunki wyjść: każdy warunek ma trzy stany, a wyjście wynika z nich bez zgadywania.

Fakt to odpowiedź na pytanie o warunek: najpierw z programu, a dopiero gdy program jej nie zna, z odpowiedzi
człowieka. Brak odpowiedzi to „nie wiadomo”. Warunku, który ocenia urząd, program nie rozstrzyga nigdy.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi.sytuacje.stan import Stan, dzien_okresu
from eliczydlo.uslugi.sytuacje.wykrywacze import Trafienie


@dataclass(frozen=True)
class Fakt:
    wartosc: str | None
    zrodlo: str
    powod: str


@dataclass(frozen=True)
class WynikWarunku:
    tekst: str
    stan: Literal["spelniony", "niespelniony", "nie_wiadomo"]
    ocenia: str
    skad: str


#: Wyjście wynika z warunków: niespełniony wyklucza, nieznany (nie urząd) każe sprawdzić, urząd zostawia decyzję.
WynikWyjscia = Literal["mozliwe", "sprawdz", "zalezy_od_urzedu", "nie_teraz"]


def _forma_firmy(stan: Stan, trafienie: Trafienie) -> Fakt:
    dzien = dzien_okresu(trafienie.okres, stan.dzisiaj)
    forma = stan.forma_na(dzien)
    if forma is None:
        return Fakt(None, "profil podatkowy", f"Brak profilu podatkowego na {dzien:%d.%m.%Y}.")
    return Fakt(forma, "profil podatkowy", f"Z profilu podatkowego na {dzien:%d.%m.%Y}.")


def _vat(stan: Stan, trafienie: Trafienie) -> Fakt:
    dzien = dzien_okresu(trafienie.okres, stan.dzisiaj)
    status = stan.vat_na(dzien)
    if status == "nieustalony":
        return Fakt(None, "profil podatkowy", f"Nie wiemy statusu VAT na {dzien:%d.%m.%Y}.")
    return Fakt(status, "profil podatkowy", f"Z profilu podatkowego na {dzien:%d.%m.%Y}.")


def zakres_zawieszenia(trafienie: Trafienie) -> tuple[date, date]:
    """Pierwszy i ostatni dzień okresu, który zawieszenie musi pokryć w całości (art. 99 ust. 7b pkt 4 ustawy o VAT).

    JPK_V7M: cały miesiąc. JPK_V7K: cały kwartał, od pierwszego miesiąca kwartału do końca jego ostatniego miesiąca."""
    rok, miesiac = int(trafienie.okres[:4]), int(trafienie.okres[5:7])
    if trafienie.klucz.startswith("JPK_V7K"):
        miesiac = (miesiac - 1) // 3 * 3 + 1
        ostatni_miesiac = miesiac + 2
    else:
        ostatni_miesiac = miesiac
    pierwszy = date(rok, miesiac, 1)
    ostatni = dzien_okresu(f"{rok:04d}-{ostatni_miesiac:02d}", date.min)
    return pierwszy, ostatni


def _zawieszenie_w_okresie(stan: Stan, trafienie: Trafienie) -> Fakt:
    """Czy zawieszenie obejmuje cały okres rozliczeniowy. Częściowe pokrycie to „nie”: przy zawieszeniu od połowy miesiąca
    okres ma dni działalności, więc obowiązek trwa. Sprawdza to `zawieszony_caly_okres` (jedna reguła, nie kopia)."""
    if trafienie.okres is None:
        return Fakt(None, "zawieszenie działalności", "Sprawa nie ma okresu rozliczeniowego, więc nie wiemy, czy zawieszenie go obejmuje.")
    pierwszy, ostatni = zakres_zawieszenia(trafienie)
    calkowity = podatki_profil.zawieszony_caly_okres(stan.conn, pierwszy, ostatni)
    return Fakt(
        "tak" if calkowity else "nie",
        "zawieszenie działalności",
        "Zawieszenie objęło cały okres rozliczeniowy." if calkowity else "Zawieszenie nie objęło całego okresu rozliczeniowego.",
    )


def _kontrola_trwa(stan: Stan, trafienie: Trafienie) -> Fakt:
    """Czy kontrola albo postępowanie trwa dziś. Pusty rejestr to brak wiedzy, nie „nie”: pytamy człowieka."""
    if not stan.postepowania:
        return Fakt(None, "postępowania podatkowe", "Rejestr postępowań jest pusty, więc nie wiemy, czy coś trwa.")
    trwa = any(podatki_postepowania.trwa_na_dzien(wpis, stan.dzisiaj) for wpis in stan.postepowania)
    return Fakt("tak" if trwa else "nie", "postępowania podatkowe", "Z rejestru postępowań.")


def _moze_zaplacic(stan: Stan, trafienie: Trafienie) -> Fakt:
    if trafienie.kwota == Decimal("0"):
        return Fakt("calosc", "wyliczenie kwoty", "Nie ma czego zapłacić.")
    return Fakt(None, "brak", "Program nie wie, czy zapłata całości jest możliwa.")


FAKTY: Mapping[str, Callable[[Stan, Trafienie], Fakt]] = {
    "forma_firmy": _forma_firmy,
    "vat": _vat,
    "zawieszenie_w_okresie": _zawieszenie_w_okresie,
    "kontrola_trwa": _kontrola_trwa,
    "moze_zaplacic": _moze_zaplacic,
}


def fakt(nazwa: str, stan: Stan, trafienie: Trafienie, odpowiedzi: Mapping[str, str]) -> Fakt:
    """Fakt z programu, a gdy program go nie zna, z odpowiedzi człowieka. Brak odpowiedzi albo `nie_wiem` to brak."""
    if nazwa in FAKTY:
        z_programu = FAKTY[nazwa](stan, trafienie)
        if z_programu.wartosc is not None:
            return z_programu
    odpowiedz = odpowiedzi.get(nazwa)
    if odpowiedz is None or odpowiedz == "nie_wiem":
        return Fakt(None, "brak", "Nie odpowiedziałeś na to pytanie.")
    return Fakt(odpowiedz, "człowiek", "Odpowiedź podana przez człowieka.")


def ocen_warunek(warunek: ks.Warunek, fakt: Fakt) -> WynikWarunku:
    """Ocena warunku. Urząd ocenia zawsze sam, więc program daje „nie wiadomo” z odnotowaniem tego."""
    if warunek.ocenia == "urzad":
        return WynikWarunku(warunek.tekst, "nie_wiadomo", "urzad", "Ocenia urząd.")
    if fakt.wartosc is None:
        return WynikWarunku(warunek.tekst, "nie_wiadomo", warunek.ocenia, fakt.powod)
    stan: Literal["spelniony", "niespelniony"] = "spelniony" if fakt.wartosc in warunek.rowne else "niespelniony"
    return WynikWarunku(warunek.tekst, stan, warunek.ocenia, fakt.powod)


def ocen_wyjscie(wyniki: Sequence[WynikWarunku]) -> WynikWyjscia:
    if any(wynik.stan == "niespelniony" for wynik in wyniki):
        return "nie_teraz"
    if any(wynik.stan == "nie_wiadomo" and wynik.ocenia != "urzad" for wynik in wyniki):
        return "sprawdz"
    if any(wynik.ocenia == "urzad" for wynik in wyniki):
        return "zalezy_od_urzedu"
    return "mozliwe"


#: Najwyżej tyle pytań pokazuje się naraz, żeby ekran nie był formularzem.
LIMIT_PYTAN = 3


def pytania_do_zadania(
    karta: ks.Karta,
    wyniki: Mapping[str, Sequence[WynikWarunku]],
    odpowiedzi: Mapping[str, str],
    wstrzymane: Collection[str],
) -> tuple[ks.Pytanie, ...]:
    """Pytania, których odpowiedź zmieni wyjście inne niż `nie_teraz`, w kolejności karty, najwyżej trzy.
    Pomija pytania już odpowiedziane (także `nie_wiem`) i wyjścia wstrzymane (z karty i z dat przepisów)."""
    potrzebne: set[str] = set()
    for wyjscie in karta.wyjscia:
        wyniki_wyjscia = wyniki.get(wyjscie.kod, ())
        if wyjscie.wstrzymane or wyjscie.kod in wstrzymane or ocen_wyjscie(wyniki_wyjscia) == "nie_teraz":
            continue
        for warunek, wynik in zip(wyjscie.warunki, wyniki_wyjscia):
            if warunek.ocenia == "czlowiek" and wynik.stan == "nie_wiadomo":
                potrzebne.add(warunek.fakt)
    pytania = tuple(p for p in karta.pytania if p.fakt in potrzebne and p.fakt not in odpowiedzi)
    return pytania[:LIMIT_PYTAN]
