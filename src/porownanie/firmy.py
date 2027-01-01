"""Fikcyjne firmy porównania: każda w `firmy/<id>/firma.toml`, czytana do `silnik.firma.Firma`."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from typing import TypeVar

from eliczydlo.silnik.firma import (
    Cechy,
    Firma,
    Forma,
    Ksiega,
    OkresCech,
    Opodatkowanie,
    StatusVat,
    Wspolnik,
)
from eliczydlo.silnik.okres import Okno

E = TypeVar("E", bound=Enum)


@dataclass(frozen=True, slots=True)
class FirmaFikcyjna:
    nip: str
    stary_program: bool
    dzien_przelaczenia: date | None
    firma: Firma


def wczytaj(katalog: Path, id: str) -> FirmaFikcyjna:
    # Id firmy to nazwa katalogu, bo plik `firma.toml` nie ma pola id.
    with (katalog / id / "firma.toml").open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    dzien = dane.get("dzien_przelaczenia")
    return FirmaFikcyjna(
        nip=_tekst(dane["nip"]),
        stary_program=_logiczna(dane["stary_program"]),
        dzien_przelaczenia=None if dzien is None else _data(dzien),
        firma=Firma(
            id=id,
            nazwa=_tekst(dane["nazwa"]),
            okresy=tuple(_okres(_tabela(t)) for t in _lista(dane["okres"])),
            wspolnicy=tuple(_wspolnik(_tabela(t)) for t in _lista(dane.get("wspolnik", []))),
        ),
    )


def wczytaj_wszystkie(katalog: Path) -> tuple[FirmaFikcyjna, ...]:
    return tuple(wczytaj(katalog, p.name) for p in sorted(katalog.iterdir()) if p.is_dir())


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise ValueError(f"oczekiwano tekstu, jest {wartosc!r}")
    return wartosc


def _logiczna(wartosc: object) -> bool:
    if not isinstance(wartosc, bool):
        raise ValueError(f"oczekiwano prawda albo fałsz, jest {wartosc!r}")
    return wartosc


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise ValueError(f"oczekiwano liczby całkowitej, jest {wartosc!r}")
    return wartosc


def _data(wartosc: object) -> date:
    if not isinstance(wartosc, date):
        raise ValueError(f"oczekiwano daty, jest {wartosc!r}")
    return wartosc


def _lista(wartosc: object) -> list[object]:
    if not isinstance(wartosc, list):
        raise ValueError(f"oczekiwano listy, jest {wartosc!r}")
    return list(wartosc)


def _tabela(wartosc: object) -> dict[str, object]:
    if not isinstance(wartosc, dict):
        raise ValueError(f"oczekiwano tabeli, jest {wartosc!r}")
    return dict(wartosc)


def _nazwa(typ: type[E], wartosc: object) -> E:
    if not isinstance(wartosc, str) or wartosc not in typ.__members__:
        raise ValueError(f"nieznana wartość {wartosc!r} dla {typ.__name__}")
    return typ[wartosc]


def _cechy(wartosc: object) -> Cechy:
    nazwy = _lista(wartosc)
    if len(nazwy) != 4:
        raise ValueError(f"cechy to cztery nazwy: forma, księga, opodatkowanie, VAT; jest {nazwy!r}")
    return Cechy(
        _nazwa(Forma, nazwy[0]),
        _nazwa(Ksiega, nazwy[1]),
        _nazwa(Opodatkowanie, nazwy[2]),
        _nazwa(StatusVat, nazwy[3]),
    )


def _okno(tabela: dict[str, object]) -> Okno:
    # Brak `do` znaczy, że okres trwa bez końca, zgodnie z `Okno`.
    koniec = tabela.get("do")
    return Okno(_data(tabela["od"]), None if koniec is None else _data(koniec))


def _okres(tabela: dict[str, object]) -> OkresCech:
    return OkresCech(_okno(tabela), _cechy(tabela["cechy"]))


def _wspolnik(tabela: dict[str, object]) -> Wspolnik:
    return Wspolnik(
        id=_tekst(tabela["id"]),
        nazwa=_tekst(tabela["nazwa"]),
        udzial_licznik=_liczba(tabela["udzial_licznik"]),
        udzial_mianownik=_liczba(tabela["udzial_mianownik"]),
        opodatkowanie=_nazwa(Opodatkowanie, tabela["opodatkowanie"]),
        okno=_okno(tabela),
    )
