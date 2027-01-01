"""Przykład operacji dla wspólnego testu wejść: stan firmy, teksty pól i oczekiwany wynik albo odmowa.

Przykład z wynikiem nie ma kodu odmowy, a przykład z odmową nie ma wyniku. Operacja, której nie da się odmówić,
ma tylko przykład z wynikiem.

Wynik typu `Plik` porównuje się po nazwie i typie MIME, a treści wymaga tylko niepustej. Bajty w przykładzie są
zastępcze i nie są porównywane.

`bez_firmy` oznacza, że operacja czyta config firmy, którego nie ma: wejścia dostają config wskazujący na brak pliku.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty


@dataclass(frozen=True, slots=True)
class PrzykladOperacji:
    klucz: str
    opis: str
    # Stan firmy przed wykonaniem, np. dodanie rachunku do bazy
    przygotuj: Callable[[Kontekst], None]
    # Nazwy pól i ich teksty, także `pozycje.0.stawka`
    teksty: tuple[tuple[str, str], ...]
    wynik: object | None
    kod_odmowy: str | None = None
    pliki: tuple[tuple[str, Plik], ...] = ()
    porty: Callable[[], Porty] | None = None
    bez_firmy: bool = False
    # Fikcyjne pliki przepisów (nazwa, treść TOML) w katalogu danych; pusty tuple to prawdziwy zbiór
    przepisy: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.wynik is None and self.kod_odmowy is None:
            raise ValueError(f"Przykład {self.klucz} nie ma ani wyniku, ani odmowy")
        if self.wynik is not None and self.kod_odmowy is not None:
            raise ValueError(f"Przykład {self.klucz} ma naraz wynik i odmowę")
