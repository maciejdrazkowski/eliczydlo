"""Operacje „Sprawdź pomysł”: lista po frazie i szczegóły jednego sposobu. Tylko odczyt, bez zapisu i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.doradca import usluga_pomysly
from eliczydlo.moduly.doradca.usluga_pomysly import ZDANIE_PUSTO
from eliczydlo.moduly.doradca.dane_pomysly import (
    PokazPomysl,
    PokazPomysly,
    SzczegolyPomyslu,
    WierszPomyslu,
    WynikPomyslow,
)
from eliczydlo.moduly.doradca.dane_sposoby import Zakladka
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.strona.widok import RodzajKolumny, Ton

_ZAKLADKI = ((Zakladka.MOZNA, "Można"), (Zakladka.UWAZAJ, "Uważaj"))


def _lista(k: Kontekst, p: PokazPomysly) -> WynikPomyslow:
    return usluga_pomysly.pomysly(k, p)


def _pokaz(k: Kontekst, p: PokazPomysl) -> SzczegolyPomyslu:
    return usluga_pomysly.pomysl(k, p)


def _zdanie(wynik: SzczegolyPomyslu) -> str:
    return wynik.zdanie


def _ton_oceny(wiersz: WierszPomyslu) -> Ton:
    return Ton.UWAGA if wiersz.zakladka is Zakladka.UWAZAJ else Ton.ZWYKLY


type OperacjaPomyslow = Operacja[PokazPomysly, WynikPomyslow, WierszPomyslu, Never] | Operacja[
    PokazPomysl, SzczegolyPomyslu, Never, Never
]

OPERACJE: tuple[OperacjaPomyslow, ...] = (
    Operacja(
        klucz="doradca.pomysly",
        nazwa="Sprawdź pomysł",
        opis="Sposoby pasujące do frazy i do firmy, z oceną, krótkim zdaniem i uwagą. Zastrzeżenie na końcu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPomysly,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="szukaj", etykieta="Co chcesz zrobić"),
            PoleWejscia(nazwa="zakladka", etykieta="Zakładka", nazwy=_ZAKLADKI),
            PoleWejscia(nazwa="wszystkie", etykieta="Pokaż wszystkie"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="kod", naglowek="Kod"),
                KolumnaWyniku(nazwa="etykieta", naglowek="Ocena", rodzaj=RodzajKolumny.STAN, ton=_ton_oceny),
                KolumnaWyniku(nazwa="nazwa", naglowek="Pomysł"),
                KolumnaWyniku(nazwa="zdanie", naglowek="W skrócie"),
                KolumnaWyniku(nazwa="komunikat", naglowek="Uwaga", brak=""),
            ),
            pusto=ZDANIE_PUSTO,
        ),
        ekran="/doradca/pomysly",
    ),
    Operacja(
        klucz="doradca.pomysl",
        nazwa="Pokaż pomysł",
        opis="Cały opis jednego sposobu: warunki, kroki, kwota, za i przeciw, wyroki i przepisy.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPomysl,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia(nazwa="kod", etykieta="Kod pomysłu"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień"),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie,
            pola=(
                KolumnaWyniku(nazwa="etykieta", naglowek="Ocena"),
                KolumnaWyniku(nazwa="komunikat", naglowek="Uwaga", brak=""),
            ),
        ),
        ekran="/doradca/pomysly",
    ),
)
