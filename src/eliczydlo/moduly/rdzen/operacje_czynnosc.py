"""Operacja sprawdzenia czynności firmy w zawieszeniu albo po końcu działalności."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_czynnosc
from eliczydlo.moduly.rdzen.dane_czynnosc import CzynnoscFirmy, SprawdzCzynnosc
from eliczydlo.operacje.deklaracja import Menu, Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_CZYNNOSCI: Nazwy = (
    (CzynnoscFirmy.BIEZACA_SPRZEDAZ, "Bieżąca sprzedaż"),
    (CzynnoscFirmy.ZABEZPIECZENIE_ZRODLA, "Zabezpieczenie źródła przychodów"),
    (CzynnoscFirmy.NALEZNOSC_SPRZED, "Przyjęcie należności ze sprzedaży"),
    (CzynnoscFirmy.ZOBOWIAZANIE_SPRZED, "Zapłata zobowiązania z wcześniejszej działalności"),
    (CzynnoscFirmy.ZBYCIE_SRODKA, "Zbycie własnego środka trwałego lub wyposażenia"),
    (CzynnoscFirmy.PRZYCHOD_FINANSOWY, "Przychód finansowy"),
    (CzynnoscFirmy.OBOWIAZEK_USTAWOWY, "Obowiązek nakazany przepisami"),
)

# Wynik to liczenie reguły, bo zdanie czyta z niego ustalenie `dozwolona`.
type OperacjaCzynnosci = Operacja[SprawdzCzynnosc, Obliczenie, Never, Never]


def _zdanie(o: Obliczenie) -> str:
    if o.ustalenie("dozwolona").wartosc is True:
        return "Tę czynność wolno wykonać."
    return "Tej czynności nie wolno teraz wykonać."


OPERACJE_CZYNNOSCI: tuple[OperacjaCzynnosci, ...] = (
    Operacja(
        klucz="rdzen.czynnosc_sprawdz",
        nazwa="Sprawdź czynność",
        opis="Sprawdza, czy czynność firmy wolno wykonać w tym dniu, w zawieszeniu albo po końcu działalności.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzCzynnosc,
        wykonaj=usluga_czynnosc.sprawdz_czynnosc,
        pola=(
            PoleWejscia("czynnosc", "Czynność", nazwy=_NAZWY_CZYNNOSCI),
            PoleWejscia("dzien", "Dzień"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        menu=Menu("Firma", 35),
    ),
)
