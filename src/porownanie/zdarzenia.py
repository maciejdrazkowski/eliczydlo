"""Zdarzenia i pytania fikcyjnej firmy z `firmy/<id>/<modul>.toml` oraz jej stan przełączenia.

Moduł nie importuje nowego silnika, bo stary program czyta te same pliki ze swojego drzewa,
w którym nowego silnika nie ma.
"""

import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from porownanie.model import Chwila, Pytanie, Zdarzenie

PLIK_FIRMY = "firma.toml"


@dataclass(frozen=True, slots=True)
class DaneFirmy:
    stary_program: bool
    dzien_przelaczenia: date | None
    zdarzenia: tuple[Zdarzenie, ...]
    pytania: tuple[Pytanie, ...]


def wczytaj(katalog: Path, id: str) -> DaneFirmy:
    """Czyta `firma.toml` i każdy inny plik TOML firmy. Nazwa pliku to moduł, który zapisuje wpisy."""
    firma = _tabela(_toml(katalog / id / PLIK_FIRMY))
    zdarzenia: list[Zdarzenie] = []
    pytania: list[Pytanie] = []
    for plik in sorted((katalog / id).glob("*.toml")):
        if plik.name == PLIK_FIRMY:
            continue
        tabela = _toml(plik)
        modul = plik.stem
        zdarzenia.extend(_zdarzenie(modul, _tabela(t)) for t in _lista(tabela.get("zdarzenie", [])))
        pytania.extend(_pytanie(modul, _tabela(t)) for t in _lista(tabela.get("pytanie", [])))
    dzien = firma.get("dzien_przelaczenia")
    return DaneFirmy(
        stary_program=_logiczna(_pole(firma, "stary_program")),
        dzien_przelaczenia=None if dzien is None else _data(dzien),
        zdarzenia=tuple(zdarzenia),
        pytania=tuple(pytania),
    )


def _toml(plik: Path) -> dict[str, object]:
    with plik.open("rb") as wejscie:
        return dict(tomllib.load(wejscie))


def _zdarzenie(modul: str, tabela: dict[str, object]) -> Zdarzenie:
    return Zdarzenie(
        nr=_liczba(_pole(tabela, "nr")),
        modul=modul,
        dzien=_data(_pole(tabela, "dzien")),
        operacja=_tekst(_pole(tabela, "operacja")),
        dane=_dane(tabela.get("dane", {})),
    )


def _pytanie(modul: str, tabela: dict[str, object]) -> Pytanie:
    return Pytanie(
        nr=_liczba(_pole(tabela, "nr")),
        modul=modul,
        na_dzien=_data(_pole(tabela, "na_dzien")),
        chwila=_chwila(_pole(tabela, "chwila")),
        co=_tekst(_pole(tabela, "co")),
        dane=_dane(tabela.get("dane", {})),
        pola=_napisy(_pole(tabela, "pola")),
        zalezy_od=_napisy(tabela.get("zalezy_od", [])),
    )


def _pole(tabela: dict[str, object], klucz: str) -> object:
    if klucz not in tabela:
        raise ValueError(f"brak pola {klucz}")
    return tabela[klucz]


def _tabela(wartosc: object) -> dict[str, object]:
    if not isinstance(wartosc, dict):
        raise ValueError(f"oczekiwano tabeli, jest {wartosc!r}")
    return dict(wartosc)


def _lista(wartosc: object) -> list[object]:
    if not isinstance(wartosc, list):
        raise ValueError(f"oczekiwano listy, jest {wartosc!r}")
    return list(wartosc)


def _napisy(wartosc: object) -> tuple[str, ...]:
    return tuple(_tekst(element) for element in _lista(wartosc))


def _dane(wartosc: object) -> tuple[tuple[str, str], ...]:
    # Wartości danych to napisy, tak jak w pliku przykładu, żeby oba silniki czytały je tak samo.
    return tuple((klucz, _tekst(pozycja)) for klucz, pozycja in _tabela(wartosc).items())


def _chwila(wartosc: object) -> Chwila:
    nazwa = _tekst(wartosc)
    if nazwa not in Chwila.__members__:
        raise ValueError(f"nieznana chwila {nazwa}")
    return Chwila[nazwa]


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise ValueError(f"oczekiwano tekstu, jest {wartosc!r}")
    return wartosc


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise ValueError(f"oczekiwano liczby całkowitej, jest {wartosc!r}")
    return wartosc


def _logiczna(wartosc: object) -> bool:
    if not isinstance(wartosc, bool):
        raise ValueError(f"oczekiwano prawda albo fałsz, jest {wartosc!r}")
    return wartosc


def _data(wartosc: object) -> date:
    # Data z godziną też jest `date`, a w pliku firmy ma być sama data.
    if isinstance(wartosc, datetime) or not isinstance(wartosc, date):
        raise ValueError(f"oczekiwano daty RRRR-MM-DD, jest {wartosc!r}")
    return wartosc
