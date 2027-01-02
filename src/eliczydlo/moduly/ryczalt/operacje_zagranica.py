"""Operacje dochodów zagranicznych ryczałtu: zapis wpisu kraju za rok i jego cofnięcie. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga_zagranica
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zagranica import (
    CofnijZagranice,
    MetodaZagraniczna,
    WynikZagranicy,
    ZapiszZagranice,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_METODY = (
    (MetodaZagraniczna.WYLACZENIE, "Wyłączenie"),
    (MetodaZagraniczna.ODLICZENIE, "Odliczenie"),
)
_NAZWY_ZRODLA = (
    (ZrodloPrzychodu.DZIALALNOSC, "Działalność"),
    (ZrodloPrzychodu.NAJEM_PRYWATNY, "Najem prywatny"),
)

type OperacjaZagranicy = (
    Operacja[ZapiszZagranice, WynikZagranicy, Never, Never] | Operacja[CofnijZagranice, WynikZagranicy, Never, Never]
)

OPERACJE_ZAGRANICA: tuple[OperacjaZagranicy, ...] = (
    Operacja(
        klucz="ryczalt.zagranica_zapisz",
        nazwa="Dochód z zagranicy",
        opis="Kraj, metoda i kwoty za rok. Zapisuje odpowiedzi i kwoty, a reguła liczy wynik przy rozliczeniu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZagranice,
        wykonaj=usluga_zagranica.zapisz_zagranice,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania dochód dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="kraj", etykieta="Kraj, w którym uzyskano dochód", podpowiedz="Kod kraju, np. DE."),
            PoleWejscia(nazwa="metoda", etykieta="Metoda opodatkowania", nazwy=_NAZWY_METODY),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="przychod", etykieta="Przychód z kraju w złotych z groszami"),
            PoleWejscia(nazwa="punkt4", etykieta="Część przychodu objęta punktem 4 w złotych z groszami"),
            PoleWejscia(
                nazwa="podatek_zaplacony",
                etykieta="Podatek zapłacony za granicą w złotych z groszami",
                podpowiedz="Przy wyłączeniu wpisz zero.",
            ),
            PoleWejscia(
                nazwa="raj",
                etykieta="Kraj z rozporządzenia o szkodliwej konkurencji podatkowej",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="punkt4_powiazany",
                etykieta="Przychód z punktu 4 od podmiotu powiązanego",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Cofnij wpis kraju. Zapis zostaje w dzienniku.",
        cofa_operacja=CofaOperacja(
            "ryczalt.zagranica_cofnij", "kod", "kod", (("rok", "rok"), ("wspolnik_id", "wspolnik_id"))
        ),
    ),
    Operacja(
        klucz="ryczalt.zagranica_cofnij",
        nazwa="Cofnij dochód z zagranicy",
        opis="Cofa wpis kraju za rok razem z jego odpowiedziami i kwotami.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZagranice,
        wykonaj=usluga_zagranica.cofnij_zagranice,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania wpis dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="kod",
                etykieta="Kod wpisu",
                podpowiedz="Kraj, metoda i źródło, np. DE.ODLICZENIE.D.",
            ),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Wpis zapisz ponownie, jeśli cofnięcie było błędem.",
    ),
)
