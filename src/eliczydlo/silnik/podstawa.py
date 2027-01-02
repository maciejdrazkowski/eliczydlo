"""Typy odczytu przepisów: podstawa, wartość, termin, tabela i protokół `Przepisy`.

Treść przepisów przychodzi z danych. Silnik czyta ją tylko przez te typy i przez `Przepisy`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.okres import Okno, Okres

if TYPE_CHECKING:
    from eliczydlo.przepisy.terminy import Przesuniecie, Wzor

__all__ = ("Brzmienie", "Podstawa", "Przepisy", "Stosowanie", "Tabela", "Termin", "Wartosc", "WierszTabeli")


@dataclass(frozen=True, slots=True)
class Wartosc:
    klucz: str
    nazwa: str
    wartosc: Decimal
    jednostka: Jednostka
    okno: Okno
    podstawy: tuple[Podstawa, ...]


@dataclass(frozen=True, slots=True)
class Termin:
    klucz: str
    nazwa: str
    najwczesniej: date | None
    dzien_ustawowy: date
    dzien: date
    podstawy: tuple[Podstawa, ...]


@dataclass(frozen=True, slots=True)
class Stosowanie:
    klucz: str
    nazwa: str
    obowiazuje: bool
    okno: Okno | None
    podstawy: tuple[Podstawa, ...]


@dataclass(frozen=True, slots=True)
class WierszTabeli:
    kod: str
    nazwa: str
    ponad: Decimal | None
    do: Decimal | None
    do_wlacznie: bool
    wartosci: tuple[Wartosc, ...]
    symbol: str = ""
    wezszy_niz_rodzaj: bool = False
    reszta: bool = False
    wyjatki: tuple[str, ...] = ()

    def wartosc(self, kolumna: str) -> Wartosc:
        for wartosc in self.wartosci:
            if wartosc.klucz == kolumna:
                return wartosc
        raise KeyError(f"Wiersz {self.kod} nie ma kolumny {kolumna}.")


@dataclass(frozen=True, slots=True)
class Tabela:
    klucz: str
    nazwa: str
    jednostka_progu: Jednostka | None
    wiersze: tuple[WierszTabeli, ...]
    okno: Okno
    podstawy: tuple[Podstawa, ...]

    def dla_kwoty(self, x: Decimal) -> WierszTabeli:
        """Wiersz progu, do którego trafia kwota.

        Wiersz z `ponad` leży nad tą granicą. Gdy poprzedni wiersz kończy się włącznie, granica
        jest wyłączona, a gdy wyłącznie, granica wchodzi do wiersza. Pierwszy wiersz zaczyna się od zera.
        """
        if self.jednostka_progu is None:
            raise ValueError(f"Tabela {self.klucz} nie jest tabelą progów, więc nie ma dla_kwoty.")
        if x < 0:
            raise ValueError(f"Kwota w tabeli {self.klucz} nie może być ujemna: {x}.")
        poprzedni: WierszTabeli | None = None
        for wiersz in self.wiersze:
            dolna_wlacznie = poprzedni is None or not poprzedni.do_wlacznie
            powyzej = wiersz.ponad is None or (x >= wiersz.ponad if dolna_wlacznie else x > wiersz.ponad)
            ponizej = wiersz.do is None or (x <= wiersz.do if wiersz.do_wlacznie else x < wiersz.do)
            if powyzej and ponizej:
                return wiersz
            poprzedni = wiersz
        raise KeyError(f"Tabela {self.klucz} nie ma wiersza dla kwoty {x}.")

    def dla_kodu(self, kod: str) -> WierszTabeli:
        for wiersz in self.wiersze:
            if wiersz.kod == kod:
                return wiersz
        raise KeyError(f"Tabela {self.klucz} nie ma kodu {kod}.")

    def dla_symbolu(self, symbol: str) -> tuple[WierszTabeli, ...]:
        return tuple(wiersz for wiersz in self.wiersze if wiersz.symbol == symbol)


@dataclass(frozen=True, slots=True)
class Brzmienie:
    podstawa: Podstawa
    jednostka: str
    tresc: str
    eli_tekstu: str
    stan_prawny: date
    sha256: str


class Przepisy(Protocol):
    """Odczyt przepisów. Brak wartości, terminu albo treści to `Odmowa`, a zły klucz to `KeyError`."""

    stan_prawny: date

    def wartosc(self, klucz: str, dzien: date) -> Wartosc: ...

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]: ...

    def tabela(self, klucz: str, dzien: date) -> Tabela: ...

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin: ...

    def wzor_terminu(self, klucz: str, dzien: date) -> tuple[Wzor, Przesuniecie, Wzor | None]: ...

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie: ...

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie: ...
