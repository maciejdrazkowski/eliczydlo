"""Operacje zwolnienia nowych podatników ryczałtu: podgląd prawa za rok i zapis oświadczenia. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga_nowi
from eliczydlo.moduly.ryczalt.dane_nowi import PokazNowych, WynikNowych, WynikZapisuNowych, ZapiszNowych
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

type OperacjaNowych = (
    Operacja[PokazNowych, WynikNowych, Never, Never] | Operacja[ZapiszNowych, WynikZapisuNowych, Never, Never]
)

OPERACJE_NOWI: tuple[OperacjaNowych, ...] = (
    Operacja(
        klucz="ryczalt.nowi_sprawdz",
        nazwa="Zwolnienie nowych podatników",
        opis=(
            "Czy zwolnienie nowych podatników przysługuje za rok, według zapisanego oświadczenia, ewidencji "
            "i kursów NBP. Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PokazNowych,
        wykonaj=usluga_nowi.pokaz_nowych,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania zwolnienie dotyczy firmy.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
    ),
    Operacja(
        klucz="ryczalt.nowi_zapisz",
        nazwa="Oświadczenie o zwolnieniu nowych podatników",
        opis=(
            "Odpowiedzi o warunkach zwolnienia, zatrudnienie, wartość majątku i dzień złożenia oświadczenia "
            "za rok. Zapisuje też wpisy rdzenia, a reguła liczy prawo przy sprawdzaniu."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszNowych,
        wykonaj=usluga_nowi.zapisz_nowych,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania oświadczenie dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pierwszy_raz",
                etykieta="Podatnik i małżonek nie prowadzili działalności przez 3 lata",
            ),
            PoleWejscia(
                nazwa="maly_przedsiebiorca",
                etykieta="Mały przedsiębiorca od rozpoczęcia do 1 stycznia roku",
            ),
            PoleWejscia(
                nazwa="etaty",
                etykieta="Przeciętne zatrudnienie w etatach w kolejnych miesiącach",
                podpowiedz="Po jednej liczbie na każdy miesiąc, oddzielone średnikami.",
            ),
            PoleWejscia(
                nazwa="majatek",
                etykieta="Wartość rzeczy udostępnionych nieodpłatnie w złotych z groszami",
                podpowiedz="Przy braku wpisz zero.",
            ),
            PoleWejscia(
                nazwa="dzien_oswiadczenia",
                etykieta="Dzień złożenia oświadczenia",
                podpowiedz="Bez złożenia zostaw puste.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="utrata",
                etykieta="Zdarzenie z ustępu 11, które odbiera prawo do zwolnienia",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Oświadczenie i kwotę majątku cofa rdzen.wpis_cofnij z listy wpisów firmy, każdy osobno.",
    ),
)
