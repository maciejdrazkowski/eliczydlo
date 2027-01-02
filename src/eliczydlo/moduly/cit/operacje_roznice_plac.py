"""Operacja zapisu różnic od płac i składek CIT: podgląd, potwierdzenie i zapis.

Żadnych reguł i SQL: to robi usługa. Nazwy członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_roznice_plac as usluga
from eliczydlo.moduly.cit.dane_roznice_plac import PodgladRoznicPlac, PropozycjaRoznicPlac, WynikRoznicPlac
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

type OperacjaRoznicePlac = Operacja[PropozycjaRoznicPlac, WynikRoznicPlac, Never, PodgladRoznicPlac]


def _miesiac_dzis(k: Kontekst) -> str:
    return f"{k.zegar.dzis():%Y-%m}"


def _zdanie_zapisu(w: WynikRoznicPlac) -> str:
    if not w.zapisane and not w.cofniete:
        zdanie = "Różnice od płac są zgodne z listą. Nic nie zapisano."
    else:
        zdanie = f"Zapisano {len(w.zapisane)} wierszy, cofnięto {len(w.cofniete)}."
    return " ".join((zdanie, *w.uwagi))


def _pytanie(p: PodgladRoznicPlac) -> str:
    return f"Zapisać różnice od płac za {p.miesiac.od:%m.%Y}?"


OPERACJE_ROZNICE_PLAC: tuple[OperacjaRoznicePlac, ...] = (
    Operacja(
        klucz="cit.roznice_plac_zapisz",
        nazwa="Zapisz różnice od płac",
        opis="Składki płatnika, wynagrodzenia i PPK, których dzień kosztu wypada w innym miesiącu niż dzień ksiąg",
        skutek=Skutek.ZAPIS,
        polecenie=PropozycjaRoznicPlac,
        wykonaj=usluga.nkup_skladek,
        pola=(
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc DRA", podstaw=_miesiac_dzis),
            PoleWejscia(
                nazwa="podzial",
                etykieta="Podział składek, gdy w terminie wpłacono część z kilku grup",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia(nazwa="miesiac_naleznosci", etykieta="Miesiąc należności"),
                    PoleWejscia(nazwa="umowa_o_prace", etykieta="Umowa o pracę"),
                    PoleWejscia(nazwa="oplacone_w_terminie", etykieta="Zapłacono w terminie za grupę"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wiersze na liście różnic.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_nkup_skladek,
            pytanie=_pytanie,
            dane=(
                KolumnaWyniku(nazwa="nalezne", naglowek="Należne składki"),
                KolumnaWyniku(nazwa="wplacono_w_terminie", naglowek="Wpłacono w terminie"),
            ),
            przycisk="Zapisz różnice",
        ),
    ),
)
