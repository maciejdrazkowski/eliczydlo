"""Operacje informacji o cenach transferowych: karta informacji, wielkość firmy, złożenie i cofnięcie złożenia.

Żadnych reguł i SQL: to robi usługa.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_tpr as usluga
from eliczydlo.moduly.cit.dane_tpr import (
    CofnietoZlozenieTpr,
    CofnijZlozenieTpr,
    OdnotujTpr,
    PokazTpr,
    ZapiszWielkoscTpr,
)
from eliczydlo.moduly.cit.reguly_tpr import KLUCZ_WYNIKU_TERMINU
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_OPISY_ZAKRESU = {
    "pelny": "pełna informacja",
    "bez_informacji_finansowych": "bez ogólnych informacji finansowych",
    "tylko_transakcje": "tylko transakcje",
}


def _wartosc(w: Obliczenie, klucz: str) -> object:
    # Ustalenia z warunkiem, np. zakres zwolnionych, są tylko wtedy, gdy zachodzi ich warunek.
    for ustalenie in w.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    return None


def _zdanie_informacji(w: Obliczenie) -> str:
    if _wartosc(w, "skladana") is not True:
        return "Za ten rok informacji o cenach transferowych nie składa się."
    termin = w.termin(KLUCZ_WYNIKU_TERMINU)
    zdania: list[str] = []
    if termin is not None:
        zdania.append(f"Informację składa się do {termin.dzien:%d.%m.%Y}.")
    zakres_pozostalych = _wartosc(w, "zakres_pozostalych")
    if isinstance(zakres_pozostalych, str):
        zdania.append(f"Zakres pozostałych transakcji: {_OPISY_ZAKRESU[zakres_pozostalych]}.")
    if _wartosc(w, "zakres_zwolnionych") is not None:
        zdania.append("Transakcje zwolnione: tylko transakcje.")
    return " ".join(zdania)


def _zdanie_wielkosci(w: Obliczenie) -> str:
    return f"Zapisano wielkość firmy. {_zdanie_informacji(w)}"


def _zdanie_zlozenia(numer: int) -> str:
    return f"Złożenie informacji zapisano, numer {numer}."


def _zdanie_cofniecia(w: CofnietoZlozenieTpr) -> str:
    return f"Cofnięto złożenie {w.zlozenie_id}. Informacja znów czeka na złożenie."


type OperacjaTpr = (
    Operacja[PokazTpr, Obliczenie, Never, Never]
    | Operacja[ZapiszWielkoscTpr, Obliczenie, Never, Never]
    | Operacja[OdnotujTpr, int, Never, Never]
    | Operacja[CofnijZlozenieTpr, CofnietoZlozenieTpr, Never, Never]
)

OPERACJE_TPR: tuple[OperacjaTpr, ...] = (
    Operacja(
        klucz="cit.tpr",
        nazwa="Informacja o cenach transferowych",
        opis=(
            "Czy informację się składa za rok, jej zakres i termin. Wzór informacji bierze się z BIP "
            "Ministerstwa Finansów, bo program go nie tworzy."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PokazTpr,
        wykonaj=usluga.pokaz_tpr,
        pola=(PoleWejscia(nazwa="rok_koniec", etykieta="Koniec roku podatkowego"),),
        wynik=WynikKarta(zdanie=_zdanie_informacji),
    ),
    Operacja(
        klucz="cit.tpr_wielkosc",
        nazwa="Wielkość firmy dla informacji o cenach transferowych",
        opis="Czy firma była mikro- albo małym przedsiębiorcą w ostatnim roku podatkowym. Od tego zależy zakres.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWielkoscTpr,
        wykonaj=usluga.zapisz_wielkosc_tpr,
        pola=(
            PoleWejscia(nazwa="rok_koniec", etykieta="Koniec roku podatkowego"),
            PoleWejscia(
                nazwa="mikro_lub_maly",
                etykieta="Czy firma była mikroprzedsiębiorcą albo małym przedsiębiorcą",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wielkosci),
    ),
    Operacja(
        klucz="cit.tpr_zlozono",
        nazwa="Odnotuj złożenie informacji o cenach transferowych",
        opis="Zapisuje złożenie informacji wysłanej poza programem. Program nie tworzy pliku informacji.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujTpr,
        wykonaj=usluga.odnotuj_tpr,
        pola=(
            PoleWejscia(nazwa="rok_koniec", etykieta="Koniec roku podatkowego"),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia"),
            PoleWejscia(nazwa="identyfikator", etykieta="Numer potwierdzenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie operacją cofnięcia złożenia.",
    ),
    Operacja(
        klucz="cit.tpr_zlozenie_cofnij",
        nazwa="Cofnij złożenie informacji o cenach transferowych",
        opis="Cofa złożenie informacji; informacja znów czeka na złożenie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZlozenieTpr,
        wykonaj=usluga.cofnij_zlozenie_tpr,
        pola=(
            PoleWejscia(nazwa="zlozenie_id", etykieta="Numer złożenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    ),
)
