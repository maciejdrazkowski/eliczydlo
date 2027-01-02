"""Dane modułu ksiąg w jednym miejscu: przykłady i wołający biorą typy stąd, a nie z osobnych plików `dane_*`."""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.dane_dekret import (
    DaneDekretu,
    KursDekretu,
    PozycjaDekretu,
    RodzajDowodu,
    Strona,
    ZapiszDekret,
    ZrodloDekretu,
    ZrodloKursu,
)
from eliczydlo.moduly.ksiegi.dane_konto import (
    DodajKonto,
    KontoPlanu,
    ListaKont,
    PokazKonta,
    RodzajKonta,
    TypSalda,
    WczytajPlanWzorcowy,
    ZmienKonto,
)
from eliczydlo.moduly.ksiegi.dane_korekta import DaneFormy, DaneKorekty
from eliczydlo.moduly.ksiegi.dane_obowiazek import DaneObowiazku, SprawdzObowiazekKsiag
from eliczydlo.moduly.ksiegi.dane_okres import (
    DaneRoku,
    OkresObrotowy,
    OtworzOkres,
    PodstawaZamkniecia,
    Poczatek,
    PokazOkresy,
    PropozycjaOkresu,
    RodzajOkresu,
    UsunOkres,
    WynikOkresow,
    ZakonczOkres,
)

__all__ = [
    "DaneDekretu",
    "DaneFormy",
    "DaneKorekty",
    "DaneObowiazku",
    "DaneRoku",
    "DodajKonto",
    "KontoPlanu",
    "KursDekretu",
    "ListaKont",
    "OkresObrotowy",
    "OtworzOkres",
    "PodstawaZamkniecia",
    "Poczatek",
    "PokazKonta",
    "PokazOkresy",
    "PozycjaDekretu",
    "PropozycjaOkresu",
    "RodzajDowodu",
    "RodzajKonta",
    "RodzajOkresu",
    "SprawdzObowiazekKsiag",
    "Strona",
    "TypSalda",
    "UsunOkres",
    "WczytajPlanWzorcowy",
    "WynikOkresow",
    "ZakonczOkres",
    "ZapiszDekret",
    "ZmienKonto",
    "ZrodloDekretu",
    "ZrodloKursu",
]
