"""Opis systemu do dokumentacji polityki: wykaz ksiąg i zbiorów oraz lista algorytmów programu."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Zbior:
    tabela: str
    zawartosc: str
    powiazania: str


# Zbiory ksiąg, które istnieją w bazie programu. Każda tabela wpisuje tu swój opis, gdy powstaje.
ZBIORY: tuple[Zbior, ...] = (
    Zbior(
        "okres_obrotowy",
        "Lata obrotowe: nazwa, pierwszy i ostatni dzień, rodzaj roku, przyczyna zakończenia ksiąg.",
        "Każdy dekret i zapis należy do roku, a polityka rachunkowości obowiązuje w dniach roku.",
    ),
    Zbior(
        "konto",
        "Plan kont: numer, nazwa, rodzaj konta i strona salda. Analityka ma numer po kropce.",
        "Analityka sumuje się do syntetyki, a zapisy wskazują konto z planu.",
    ),
    Zbior(
        "polityka_rachunkowosci",
        "Wersje polityki rachunkowości z datą obowiązywania: uchwała, załącznik, uproszczenia i dane opisowe.",
        "Okresy liczy się regułami polityki obowiązującej w ich dniach, a zamknięte lata zostają przy swojej wersji.",
    ),
)


def algorytmy() -> tuple[str, ...]:
    # Spis zbiera wybory także od tego modułu, więc czyta się go dopiero przy składaniu dokumentu.
    from eliczydlo.moduly import spis

    return tuple(sorted({wybor.klucz for wybor in spis.wybory()}))


def moduly() -> tuple[str, ...]:
    # Przedrostek klucza wyboru to nazwa modułu, np. `ksiegi` z `ksiegi.okres_obrotowy`.
    return tuple(sorted({klucz.partition(".")[0] for klucz in algorytmy()}))
