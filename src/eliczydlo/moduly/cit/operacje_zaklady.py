"""Operacje informacji o zakładach CIT-ST: zapis zakładów roku, ich odczyt i odnotowanie złożenia.

Żadnych reguł i SQL: to robi usługa.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_zaklady as usluga
from eliczydlo.moduly.cit.dane_zaklady import (
    ListaZakladow,
    OdnotujZaklady,
    PokazZaklady,
    WynikZlozeniaZaklady,
    Zaklad,
    ZapisaneZaklady,
    ZapiszZaklady,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista


def _zdanie_zapisu(w: ZapisaneZaklady) -> str:
    if w.liczba == 0:
        return f"Zapisano: za {w.rok_kalendarzowy} rok spółka nie ma zakładów poza gminą siedziby."
    return f"Zapisano {w.liczba} zakładów za {w.rok_kalendarzowy} rok."


def _zdanie_zlozenia(w: WynikZlozeniaZaklady) -> str:
    return f"Złożenie informacji CIT-ST za {w.rok_kalendarzowy} rok zostało odnotowane."


type OperacjaZaklady = (
    Operacja[ZapiszZaklady, ZapisaneZaklady, Never, Never]
    | Operacja[PokazZaklady, ListaZakladow, Zaklad, Never]
    | Operacja[OdnotujZaklady, WynikZlozeniaZaklady, Never, Never]
)

OPERACJE_ZAKLADY: tuple[OperacjaZaklady, ...] = (
    Operacja(
        klucz="cit.zaklady_zapisz",
        nazwa="Zapisz zakłady",
        opis="Zakłady spółki za rok z gminą siedziby; bez zakładów zapisz pustą listę",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZaklady,
        wykonaj=usluga.zapisz_zaklady,
        pola=(
            PoleWejscia(nazwa="rok_kalendarzowy", etykieta="Rok kalendarzowy, którego dotyczy stan"),
            PoleWejscia(nazwa="gmina_siedziby", etykieta="Gmina siedziby spółki"),
            PoleWejscia(
                nazwa="zaklady",
                etykieta="Zakłady",
                pozycje=(
                    PoleWejscia(nazwa="gmina", etykieta="Gmina zakładu"),
                    PoleWejscia(nazwa="powiat", etykieta="Powiat zakładu"),
                    PoleWejscia(nazwa="wojewodztwo", etykieta="Województwo zakładu"),
                    PoleWejscia(nazwa="zatrudnieni", etykieta="Osoby zatrudnione na umowę o pracę"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz zakłady jeszcze raz.",
    ),
    Operacja(
        klucz="cit.zaklady_pokaz",
        nazwa="Zakłady CIT-ST",
        opis="Zakłady zapisane za rok, do przepisania do informacji CIT-ST",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZaklady,
        wykonaj=usluga.pokaz_zaklady,
        pola=(PoleWejscia(nazwa="rok_kalendarzowy", etykieta="Rok kalendarzowy"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="gmina", naglowek="Gmina"),
                KolumnaWyniku(nazwa="powiat", naglowek="Powiat"),
                KolumnaWyniku(nazwa="wojewodztwo", naglowek="Województwo"),
                KolumnaWyniku(nazwa="zatrudnieni", naglowek="Zatrudnieni"),
            ),
            pusto="Nie ma zakładów za ten rok.",
            dodaj="cit.zaklady_zapisz",
        ),
    ),
    Operacja(
        klucz="cit.zaklady_zlozono",
        nazwa="Odnotuj złożenie informacji CIT-ST",
        opis="Zapisuje złożenie informacji o zakładach, które wysłano poza programem",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujZaklady,
        wykonaj=usluga.odnotuj_zlozenie_zaklady,
        pola=(
            PoleWejscia(nazwa="rok_kalendarzowy", etykieta="Rok kalendarzowy, którego dotyczy informacja"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie na liście złożeń.",
    ),
)
