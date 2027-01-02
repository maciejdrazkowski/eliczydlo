"""Operacje podatku od przychodów z budynków: odpowiedź o roku, zapis budynków miesiąca i ich odczyt.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_budynki as usluga
from eliczydlo.moduly.cit.dane_budynki import (
    Budynek,
    ListaBudynkow,
    OdpowiedzNaBudynki,
    PokazBudynki,
    ZapisaneBudynki,
    ZapisanaOdpowiedz,
    ZapiszBudynki,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst

_PODPOWIEDZ_POWIERZCHNI = "Powierzchnia z dokumentacji budynku, najwyżej dwa miejsca po przecinku."
_PODPOWIEDZ_WARTOSCI = (
    "Wartość z ewidencji na pierwszy dzień miesiąca, a w miesiącu wprowadzenia na dzień wprowadzenia."
)
_PODPOWIEDZ_PRZYCHODOW = "Przychody podmiotów powiązanych z budynków w tym miesiącu. Bez takich podmiotów wpisz 0."


def _miesiac_dzis(k: Kontekst) -> str:
    return f"{k.zegar.dzis():%Y-%m}"


def _zdanie_odpowiedzi(w: ZapisanaOdpowiedz) -> str:
    if w.sa_budynki:
        return f"Zapisano: w roku {w.rok.od.year} spółka ma budynki, od których płaci podatek."
    return f"Zapisano: w roku {w.rok.od.year} spółka nie ma budynków, od których płaci podatek."


def _zdanie_zapisu(w: ZapisaneBudynki) -> str:
    return f"Zapisano {w.liczba} budynków za {w.miesiac.od.month:02d}.{w.miesiac.od.year}."


type OperacjaBudynki = (
    Operacja[OdpowiedzNaBudynki, ZapisanaOdpowiedz, Never, Never]
    | Operacja[ZapiszBudynki, ZapisaneBudynki, Never, Never]
    | Operacja[PokazBudynki, ListaBudynkow, Budynek, Never]
)

OPERACJE_BUDYNKI: tuple[OperacjaBudynki, ...] = (
    Operacja(
        klucz="cit.budynki_odpowiedz",
        nazwa="Odpowiedz o budynki w roku",
        opis="Czy spółka w roku podatkowym ma budynki, od których płaci podatek z budynków",
        skutek=Skutek.ZAPIS,
        polecenie=OdpowiedzNaBudynki,
        wykonaj=usluga.odpowiedz_na_budynki,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Dzień w roku podatkowym"),
            PoleWejscia(nazwa="sa_budynki", etykieta="Spółka ma budynki, od których płaci podatek"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_odpowiedzi),
        cofniecie="Odpowiedz o budynki jeszcze raz.",
    ),
    Operacja(
        klucz="cit.budynki_zapisz",
        nazwa="Zapisz budynki miesiąca",
        opis="Budynki za miesiąc z powierzchniami i wartościami oraz przychody podmiotów powiązanych",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszBudynki,
        wykonaj=usluga.zapisz_budynki,
        pola=(
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc, za który zapisujesz budynki"),
            PoleWejscia(
                nazwa="budynki",
                etykieta="Budynki w miesiącu",
                pozycje=(
                    PoleWejscia(nazwa="nazwa", etykieta="Nazwa budynku"),
                    PoleWejscia(
                        nazwa="wartosc_poczatkowa",
                        etykieta="Wartość początkowa w złotych z groszami",
                        podpowiedz=_PODPOWIEDZ_WARTOSCI,
                    ),
                    PoleWejscia(
                        nazwa="powierzchnia",
                        etykieta="Powierzchnia całkowita",
                        podpowiedz=_PODPOWIEDZ_POWIERZCHNI,
                    ),
                    PoleWejscia(
                        nazwa="powierzchnia_oddana",
                        etykieta="Powierzchnia oddana do używania",
                        podpowiedz=_PODPOWIEDZ_POWIERZCHNI,
                    ),
                    PoleWejscia(
                        nazwa="powierzchnia_spoleczna",
                        etykieta="Powierzchnia lokali programów społecznych",
                        podpowiedz=_PODPOWIEDZ_POWIERZCHNI,
                    ),
                    PoleWejscia(nazwa="zwolniony_program", etykieta="Budynek w programie zwolnionym z podatku"),
                ),
            ),
            PoleWejscia(
                nazwa="przychody_powiazanych",
                etykieta="Przychody podmiotów powiązanych z budynków",
                podpowiedz=_PODPOWIEDZ_PRZYCHODOW,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz budynki miesiąca jeszcze raz.",
    ),
    Operacja(
        klucz="cit.budynki_pokaz",
        nazwa="Budynki miesiąca",
        opis="Budynki zapisane za wybrany miesiąc",
        skutek=Skutek.ODCZYT,
        polecenie=PokazBudynki,
        wykonaj=usluga.pokaz_budynki,
        pola=(PoleWejscia(nazwa="miesiac", etykieta="Miesiąc", podstaw=_miesiac_dzis),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
                KolumnaWyniku(nazwa="wartosc_poczatkowa", naglowek="Wartość początkowa"),
                KolumnaWyniku(nazwa="powierzchnia", naglowek="Powierzchnia"),
                KolumnaWyniku(nazwa="powierzchnia_oddana", naglowek="Oddana"),
                KolumnaWyniku(nazwa="powierzchnia_spoleczna", naglowek="Społeczna"),
                KolumnaWyniku(nazwa="zwolniony_program", naglowek="Zwolniony"),
            ),
            pusto="Nie ma budynków za ten miesiąc.",
            dodaj="cit.budynki_zapisz",
        ),
    ),
)
