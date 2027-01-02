"""Dane wyceny spisu z natury: pozycja spisu, wskaźnik kosztów ubocznych i wartość spisu. Wejścia reguł, bez wyniku."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto


class RodzajSkladnika(Enum):
    TOWAR = auto()
    MATERIAL = auto()
    # Półwyrób, wyrób gotowy albo brak własnej produkcji. Wycenia się je według kosztu wytworzenia.
    WYROB = auto()
    ODPAD = auto()
    # Produkcja niezakończona w usługach i budownictwie. Nie ma ceny rynkowej, tylko koszt.
    PRODUKCJA_USLUG = auto()
    WARTOSC_DEWIZOWA = auto()
    ZWIERZE = auto()
    # Towar obcy w zakładzie. Ujmuje się go ilościowo, a jego wartości się nie wylicza.
    OBCY = auto()


@dataclass(frozen=True, slots=True)
class DaneWycenyPozycji:
    rodzaj: RodzajSkladnika
    # W jednostce, do której odnosi się cena. Przy zwierzętach zwykle waga, a przy walucie liczba jednostek waluty.
    ilosc: Decimal
    # Cena zakupu, koszt wytworzenia albo cena zakupu waluty z dnia spisu.
    cena_pierwotna: Decimal | None
    # Cena rynkowa z dnia spisu. Przy odpadzie to oszacowanie, a przy wyrobie służy do niższej wyceny.
    cena_biezaca: Decimal | None
    # Brak oznacza wycenę po cenach zakupu. Wartość oznacza wycenę po cenach nabycia, z tym wskaźnikiem.
    wskaznik_ubocznych: Decimal | None
    # Na jednostkę. Dotyczy tylko produkcji usług, gdzie dolną granicą jest koszt materiałów.
    materialy_bezposrednie: Decimal | None
    # Kurs NBP na koniec roku. Dotyczy tylko wartości dewizowej wycenianej na koniec roku.
    kurs_sredni: Decimal | None
    koniec_roku: bool
    # Właściciel towaru obcego. Bez niego nie wiadomo, czyją stanowi własność.
    wlasciciel: str | None


@dataclass(frozen=True, slots=True)
class DaneWskaznika:
    # Kolumny 12 i 13 księgi od początku roku do dnia spisu.
    zakup_towarow: Decimal
    koszty_uboczne: Decimal


@dataclass(frozen=True, slots=True)
class DaneWartosciSpisu:
    # Wartości pozycji już wycenionych w złotych z groszami. Część przypadającą na ten spis podaje użytkownik.
    wartosci: tuple[Decimal, ...]
    pomniejszenie_22p: Decimal
    pomniejszenie_niezaplacone: Decimal
