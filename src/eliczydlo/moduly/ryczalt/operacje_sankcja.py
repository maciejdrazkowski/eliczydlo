"""Operacje sankcji z art. 17 ryczałtu: podgląd ryczałtu i zapis decyzji organu.

Bez reguł, SQL i sieci. Liczy to `reguly_sankcja`.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga_sankcja
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_sankcja import PokazSankcje, WynikDecyzji, WynikSankcji, ZapiszDecyzje
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_PUNKTU = (
    (Punkt.P1, "Punkt 1"),
    (Punkt.P1B, "Punkt 1b"),
    (Punkt.P2, "Punkt 2"),
    (Punkt.P2A, "Punkt 2a"),
    (Punkt.P2B, "Punkt 2b"),
    (Punkt.P3, "Punkt 3"),
    (Punkt.P4, "Punkt 4"),
    (Punkt.P5, "Punkt 5"),
    (Punkt.P6, "Punkt 6"),
    (Punkt.P7, "Punkt 7"),
    (Punkt.P8, "Punkt 8"),
    (Punkt.ZBYCIE_PRAW, "Zbycie praw i nieruchomości"),
)

type OperacjaSankcji = (
    Operacja[PokazSankcje, WynikSankcji, Never, Never] | Operacja[ZapiszDecyzje, WynikDecyzji, Never, Never]
)

OPERACJE_SANKCJA: tuple[OperacjaSankcji, ...] = (
    Operacja(
        klucz="ryczalt.sankcja_pokaz",
        nazwa="Ryczałt od przychodu spoza ewidencji",
        opis="Ryczałt z art. 17, gdyby organ określił przychód spoza ewidencji. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSankcje,
        wykonaj=usluga_sankcja.pokaz_sankcje,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień uzyskania przychodu"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania podgląd dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przychod",
                etykieta="Przychód, który organ może określić, w złotych z groszami",
                podpowiedz="Przy wspólniku wpisz jego część przychodu, a ryczałt liczy się od niej.",
            ),
            PoleWejscia(
                nazwa="punkt",
                etykieta="Punkt art. 12 ust. 1",
                nazwy=_NAZWY_PUNKTU,
                podpowiedz="Przy sprzedaży produktów rolnych punkt jest bez znaczenia, liczy się punkt 8.",
            ),
            PoleWejscia(nazwa="sprzedaz_rolna", etykieta="Sprzedaż produktów rolnych"),
        ),
        wynik=WynikKarta(
            zdanie=lambda _wynik: "Tyle wyniesie ryczałt, jeżeli organ określi przychód spoza ewidencji.",
            pola=(
                KolumnaWyniku("podstawa", "Przychód spoza ewidencji"),
                KolumnaWyniku("ryczalt", "Ryczałt od przychodu spoza ewidencji"),
            ),
        ),
    ),
    Operacja(
        klucz="ryczalt.decyzja_organu_zapisz",
        nazwa="Zapisz decyzję organu o ryczałcie z art. 17",
        opis=(
            "Przychód i ryczałt z decyzji organu, zapisane na rok. Program nie dopisuje tego przychodu "
            "do ewidencji."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDecyzje,
        wykonaj=usluga_sankcja.zapisz_decyzje,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania decyzja dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="przychod", etykieta="Przychód z decyzji w złotych z groszami"),
            PoleWejscia(nazwa="ryczalt", etykieta="Ryczałt z decyzji w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Cofnij oba wpisy decyzji na liście wpisów firmy.",
    ),
)
