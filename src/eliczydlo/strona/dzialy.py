"""Działy górnego paska i miejsce każdej grupy menu: dział, sekcja otwartego działu albo strona Więcej.

Każda nazwa `Menu.grupa` ma dokładnie jedno miejsce w `GRUPY`. Jedno dodatkowe wejście daje `DODATKOWE_WIECEJ`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.strona.ekrany import Ekran


class Dzial(Enum):
    # Kolejność członków to kolejność działów na pasku
    DZIS = "Dziś"
    SPRZEDAZ = "Sprzedaż"
    ZAKUPY = "Zakupy"
    ROZLICZENIE = "Rozliczenie"
    DORADCA = "Doradca"

    @property
    def ikona(self) -> str:
        return _IKONY[self]


_IKONY: dict[Dzial, str] = {
    Dzial.DZIS: "dzis",
    Dzial.SPRZEDAZ: "sprzedaz",
    Dzial.ZAKUPY: "zakupy",
    Dzial.ROZLICZENIE: "rozliczenie",
    Dzial.DORADCA: "doradca",
}

# Rzadsze pozycje działu Rozliczenie stoją zwinięte na dole ekranu, pod główną listą
_WIECEJ_W_ROZLICZENIU = "Więcej w dziale Rozliczenie"


@dataclass(frozen=True, slots=True)
class Miejsce:
    # Dział, w którym stoi grupa, albo None, gdy grupa stoi na stronie Więcej
    dzial: Dzial | None
    # Nagłówek sekcji; pusty napis to główna lista działu
    tytul: str
    # Ikona pozycji na tym miejscu; pusta, gdy pozycja nie ma ikony
    ikona: str = ""


# Każda grupa menu z rejestru i z ekranów ma tu dokładnie jedno miejsce
GRUPY: dict[str, Miejsce] = {
    "Dziś": Miejsce(Dzial.DZIS, ""),
    "Sprzedaż": Miejsce(Dzial.SPRZEDAZ, ""),
    "Zakupy": Miejsce(Dzial.ZAKUPY, ""),
    "Miesiąc": Miejsce(Dzial.ROZLICZENIE, ""),
    "Podatki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "PIT": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "CIT": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Podatki spółki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "VAT i JPK": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "ZUS": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Bank": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Rozrachunki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Doradca": Miejsce(Dzial.DORADCA, ""),
    "Księga": Miejsce(None, "Księga"),
    "Ryczałt": Miejsce(None, "Księga"),
    "Księgi": Miejsce(None, "Księga"),
    "Kontrola ksiąg": Miejsce(None, "Księga"),
    "Płace": Miejsce(None, "Pracownicy"),
    "Środki trwałe": Miejsce(None, "Sprzęt i samochody"),
    "Kontrahenci": Miejsce(None, "Klienci i sprzedawcy"),
    "Urząd": Miejsce(None, "Rok i urzędy"),
    "Rok i urzędy": Miejsce(None, "Rok i urzędy"),
    "Ustawienia": Miejsce(None, "Firma"),
    "Firma": Miejsce(None, "Firma"),
}

# Makieta pokazuje Bank także na stronie Więcej, więc ta grupa ma drugie, dodatkowe wejście
DODATKOWE_WIECEJ: dict[str, Miejsce] = {
    "Bank": Miejsce(None, "Bank", "bank"),
}


def miejsce(grupa: str) -> Miejsce:
    try:
        return GRUPY[grupa]
    except KeyError:
        raise ValueError(f"Grupa menu „{grupa}” nie ma miejsca w działach ani na stronie Więcej.") from None


def nieznane_grupy(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Nazwa spoza GRUPY nie ma miejsca, więc menu nie może jej pokazać
    grupy = {op.menu.grupa for op in rejestr.wszystkie() if op.menu is not None}
    grupy |= {ekran.menu.grupa for ekran in ekrany if ekran.menu is not None}
    return tuple(sorted(grupy - GRUPY.keys()))
