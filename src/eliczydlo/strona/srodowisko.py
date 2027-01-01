"""Środowisko szablonów strony. Brakująca zmienna w szablonie przerywa rysowanie zamiast dać pusty napis."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia

KATALOG_SZABLONOW = Path(__file__).parent / "szablony"


def id_pola(klucz: str) -> str:
    # Kropka w id psuje selektory CSS i `#id` w skryptach, a przedrostek odróżnia id pól od reszty strony
    return "p-" + klucz.replace(".", "-")


def zbuduj_srodowisko(csrf: Callable[[], str]) -> Environment:
    # Autoescape włączony na stałe: tekst z bazy trafia do HTML tylko jako tekst
    srodowisko = Environment(
        loader=FileSystemLoader(KATALOG_SZABLONOW),
        undefined=StrictUndefined,
        autoescape=True,
    )
    srodowisko.globals["csrf"] = csrf
    # Makro `zastrzezenie` bierze stały tekst stąd, żeby szablony nie miały własnej kopii zdania
    srodowisko.globals["tekst_zastrzezenia"] = tekst_zastrzezenia
    srodowisko.filters["id_pola"] = id_pola
    return srodowisko
