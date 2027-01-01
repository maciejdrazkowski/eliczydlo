"""Pozycja miesiąca i wybór człowieka. Typ leży w silniku, bo moduły nie mogą importować `doradca`.

Dane tych typów nie zawierają kwot, które liczy doradca. Kwota jest wartością pozycji, a skutek wyboru
podaje moduł źródła.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.odmowa import OpisOdmowy

# Kod „zostaw” oznacza pozycję, która zostaje bez zmian, więc nie może być jednym z wariantów.
_KOD_ZOSTAW = "zostaw"


class GrupaPozycji(Enum):
    ODPOWIEDZ = "odpowiedz"
    SPRAWDZ = "sprawdz"
    ZABLOKOWANE = "zablokowane"
    GOTOWE = "gotowe"


@dataclass(frozen=True, slots=True)
class ParaPozycji:
    """Wskazanie jednej pozycji w całym programie."""

    zrodlo: str
    id: str


@dataclass(frozen=True, slots=True)
class WariantPozycji:
    kod: str
    # Nazwa bez kwot, bo kwoty liczy doradca.
    nazwa: str
    # Kwoty i miesiąc skutku, np. „Społeczne 1 600,00 zł, zdrowotna 400,00 zł, wpis w listopadzie”.
    opis: str = ""
    # Na przykład „Nie księguję” wymaga podania powodu.
    wymaga_notatki: bool = False
    # Adres formularza zamiast zwykłego wyboru. Pusty adres znaczy zwykły wybór.
    adres: str = ""


@dataclass(frozen=True, slots=True)
class PozycjaMiesiaca:
    zrodlo: str
    # Para jest trwała i niepowtarzalna, np. `faktury.zakup` i `17`.
    id: str
    rodzaj: str
    nazwa: str
    dzien: date
    kwota: Decimal | None
    waluta: str
    grupa: GrupaPozycji
    # Proponowany sposób ujęcia. Brak kodu dopuszczają tylko grupy ODPOWIEDZ i ZABLOKOWANE.
    kod: str | None
    warianty: tuple[WariantPozycji, ...]
    # Pusty tekst znaczy, że doradca pyta „Jak ująć: {nazwa}?”.
    pytanie: str
    # Powód, dla którego pozycja wymaga sprawdzenia, np. „Kwota 4 razy większa niż najwyższa dotąd”.
    uwaga: str
    # Powód odmowy ustawia się tylko dla pozycji zablokowanej.
    powod: OpisOdmowy | None
    # Najpierw muszą być zaksięgowane te pozycje.
    zalezy_od: tuple[ParaPozycji, ...]
    # Pozycja czeka na JPK, bo zmienia VAT.
    wplyw_na_vat: bool
    adres: str
    # SHA-256 danych, od których zależy ujęcie.
    skrot_danych: str
    # Zapis stałej reguły. Pusty tekst znaczy, że reguły nie ma.
    operacja_reguly: str

    def __post_init__(self) -> None:
        if self.grupa in (GrupaPozycji.SPRAWDZ, GrupaPozycji.GOTOWE) and self.kod is None:
            raise ValueError(f"Pozycja {self.zrodlo} {self.id} w grupie {self.grupa.value} wymaga kodu.")
        if (self.powod is not None) != (self.grupa is GrupaPozycji.ZABLOKOWANE):
            raise ValueError(
                f"Pozycja {self.zrodlo} {self.id}: powód odmowy jest tylko w grupie zablokowane."
            )
        kody = [wariant.kod for wariant in self.warianty]
        if len(set(kody)) != len(kody):
            raise ValueError(f"Pozycja {self.zrodlo} {self.id}: warianty powtarzają kod.")
        if _KOD_ZOSTAW in kody:
            raise ValueError(f"Pozycja {self.zrodlo} {self.id}: kod „{_KOD_ZOSTAW}” nie jest wariantem.")


@dataclass(frozen=True, slots=True)
class WyborPozycji:
    zrodlo: str
    id: str
    kod: str
    notatka: str = ""


@dataclass(frozen=True, slots=True)
class SkutekPozycji:
    zrodlo: str
    id: str
    # None znaczy, że pozycja nie tworzy kosztu.
    koszt: Decimal | None
    # None znaczy, że firma nie odlicza VAT albo pozycja nie ma VAT.
    vat_odliczony: Decimal | None
    # Powstaje przelew do zrobienia.
    do_przelewu: bool
    # Np. „Kolumna 15, listopad 2026”.
    opis: str
