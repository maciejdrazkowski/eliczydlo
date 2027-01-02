"""Operacja terminów zgłoszeń do ZUS dla umowy płacowej. Bez reguł, SQL i sieci; nic nie zapisuje."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.place import usluga_terminy_zgloszen as usluga
from eliczydlo.moduly.place.dane_terminy_zgloszen import ListaTerminowUmowy, PytanieTerminow, TerminUmowy
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikLista
from eliczydlo.silnik.kontekst import Kontekst


def _lista(k: Kontekst, p: PytanieTerminow) -> ListaTerminowUmowy:
    # Typ wyniku rejestr czyta z adnotacji funkcji, więc wykonawca nie może być lambdą.
    return ListaTerminowUmowy(usluga.terminy_umowy(k, p))


type OperacjaTerminowZgloszen = Operacja[PytanieTerminow, ListaTerminowUmowy, TerminUmowy, Never]

OPERACJE_TERMINOW_ZGLOSZEN: tuple[OperacjaTerminowZgloszen, ...] = (
    Operacja(
        klucz="place.terminy_zgloszen",
        nazwa="Terminy zgłoszeń do ZUS umowy",
        opis="Terminy ZUA, ZZA, ZWUA, ZIUA i RUD dla umowy płacowej. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PytanieTerminow,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="art_18_ust_12", etykieta="Pracownik z art. 18 ust. 12 ustawy o systemie ubezpieczeń"),
            PoleWejscia(
                nazwa="termin_skladek",
                etykieta="Termin składek za miesiąc zatrudnienia, tylko dla pracownika z art. 18 ust. 12",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zmiana_danych",
                etykieta="Dzień zmiany danych w zgłoszeniu, puste znaczy brak zmiany",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zmiana_tytulu",
                etykieta="Dzień zmiany tytułu ubezpieczenia, puste znaczy brak zmiany",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="decyzja_pip",
                etykieta="Dzień ostatecznej decyzji PIP albo prawomocnego orzeczenia, puste znaczy brak decyzji",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="dokument", naglowek="Dokument", nazwy=tuple(usluga.NAZWY_DOKUMENTU.items())),
                KolumnaWyniku(nazwa="zdarzenie", naglowek="Zdarzenie"),
                KolumnaWyniku(nazwa="termin", naglowek="Termin"),
                KolumnaWyniku(nazwa="odnotowano", naglowek="Odnotowano", brak=""),
            ),
            pusto="Ta umowa nie ma terminów zgłoszeń do ZUS.",
        ),
    ),
)
