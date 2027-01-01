"""Zapis i odczyt obiektów porównania w pliku JSON.

Plik jest czytany na nowo przy każdym biegu, więc format musi odtwarzać typy
bez zgadywania. Typ każdego pola bierze się z adnotacji dataclassy.
"""

import dataclasses
import json
from collections.abc import Callable
from datetime import date
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, cast, get_args, get_origin, get_type_hints

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


def zapisz(plik: Path, dane: tuple[DataclassInstance, ...]) -> None:
    tekst = json.dumps([_do_json(obiekt) for obiekt in dane], ensure_ascii=False, indent=2)
    # Bajty zamiast trybu tekstowego, bo na Windows tryb tekstowy zamieniłby końce linii.
    plik.write_bytes((tekst + "\n").encode("utf-8"))


def wczytaj[T: DataclassInstance](plik: Path, typ: type[T]) -> tuple[T, ...]:
    dane = json.loads(plik.read_bytes())
    if not isinstance(dane, list):
        raise ValueError(f"{plik}: oczekiwana lista obiektów")
    return tuple(cast(T, _z_json(typ, pozycja)) for pozycja in dane)


def _do_json(wartosc: object) -> object:
    if isinstance(wartosc, Enum):
        return wartosc.name
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, tuple):
        return [_do_json(element) for element in wartosc]
    if isinstance(wartosc, (str, int)):
        return wartosc
    if dataclasses.is_dataclass(wartosc) and not isinstance(wartosc, type):
        return {
            pole.name: _do_json(getattr(wartosc, pole.name))
            for pole in dataclasses.fields(wartosc)
        }
    raise TypeError(f"nieobsługiwany typ w zapisie: {type(wartosc).__name__}")


def _z_json(typ: object, dane: object) -> object:
    if typ is str:
        if not isinstance(dane, str):
            raise ValueError(f"oczekiwano tekstu, jest {dane!r}")
        return dane
    if typ is int:
        if not isinstance(dane, int):
            raise ValueError(f"oczekiwano liczby całkowitej, jest {dane!r}")
        return dane
    if typ is date:
        if not isinstance(dane, str):
            raise ValueError(f"oczekiwano daty RRRR-MM-DD, jest {dane!r}")
        return date.fromisoformat(dane)
    if isinstance(typ, type) and issubclass(typ, Enum):
        if not isinstance(dane, str):
            raise ValueError(f"oczekiwano nazwy {typ.__name__}, jest {dane!r}")
        return typ[dane]
    if get_origin(typ) is tuple:
        if not isinstance(dane, list):
            raise ValueError(f"oczekiwano listy, jest {dane!r}")
        typy = get_args(typ)
        if len(typy) == 2 and typy[1] is Ellipsis:
            return tuple(_z_json(typy[0], pozycja) for pozycja in dane)
        # Krotka stałej długości, na przykład `cechy`, ma jeden typ na każdą pozycję.
        if len(typy) != len(dane):
            raise ValueError(f"oczekiwano {len(typy)} pozycji, jest {len(dane)}")
        return tuple(
            _z_json(typ_pozycji, pozycja)
            for typ_pozycji, pozycja in zip(typy, dane, strict=True)
        )
    if isinstance(typ, type) and dataclasses.is_dataclass(typ):
        if not isinstance(dane, dict):
            raise ValueError(f"oczekiwano obiektu {typ.__name__}, jest {dane!r}")
        hints = get_type_hints(typ)
        pola = {
            pole.name: _z_json(hints[pole.name], dane[pole.name])
            for pole in dataclasses.fields(typ)
        }
        # Konstruktor dataclassy przyjmuje pola po nazwie, a typ jest znany dopiero w czasie biegu.
        return cast(Callable[..., object], typ)(**pola)
    raise TypeError(f"nieobsługiwany typ w odczycie: {typ!r}")
