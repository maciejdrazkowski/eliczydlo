"""Kodek JSON silnika: dataclassy zamieniane na tekst i z powrotem.

Klucze idą w kolejności pól dataclassy, więc ten sam obiekt zawsze daje ten
sam tekst. JSON nie ma `Decimal` ani dat, więc kwoty i daty są napisami.
Enum zapisuje się po nazwie, żeby zmiana numeru wartości nie psuła
zapisanych danych. Unia z kilkoma typami (np. `date | bool | str`) zapisuje się
jako obiekt `{"typ": ..., "wartosc": ...}`, bo sam tekst nie mówi, czy to data, czy napis.
Ślad obliczenia (`silnik.slad.Obliczenie`) idzie własną postacią, także gdy jest zagnieżdżony w innym obiekcie.

Błędy kodeka są błędami programu (`ValueError`), nie `Odmowa`. Nieznane albo
brakujące pole znaczy, że kod i zapis się rozjechały, a użytkownik tego nie
naprawi.
"""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

    from _typeshed import DataclassInstance


# Typy unii w tej postaci zwraca `typing`: `X | Y` i `Optional[X]`.
_UNIE: frozenset[object] = frozenset((types.UnionType, typing.Union))


def do_json(obiekt: object) -> str:
    return json.dumps(_do_wartosci(obiekt, None), ensure_ascii=False)


def do_slownika(obiekt: DataclassInstance) -> dict[str, object]:
    """Pola dataclassy w kolejności pól, jeszcze bez zamiany na tekst. Ślad składa z nich własny kształt."""
    return _do_pol(obiekt)


def z_json[T](typ: type[T], tekst: str) -> T:
    dane: object = json.loads(tekst)
    return cast("T", _z_typu(typ, dane, typ.__name__))


def z_slownika[T: DataclassInstance](typ: type[T], dane: dict[str, object]) -> T:
    return cast("T", _z_dataklase(typ, dane, typ.__name__))


def _do_wartosci(wartosc: object, typ: object) -> object:
    # Typ z pola jest potrzebny tylko dla unii: napis i data w JSON wyglądają tak samo.
    if wartosc is None:
        return None
    if typing.get_origin(typ) in _UNIE:
        czlony = tuple(czlon for czlon in typing.get_args(typ) if czlon is not type(None))
        if len(czlony) == 1:
            return _do_wartosci(wartosc, czlony[0])
        return _do_unii(wartosc, czlony)
    # Enum przed int i str, bo `StrEnum` i `IntEnum` są ich podklasami.
    if isinstance(wartosc, Enum):
        return wartosc.name
    if isinstance(wartosc, bool | int | str):
        return wartosc
    if isinstance(wartosc, Decimal):
        if not wartosc.is_finite():
            raise ValueError(f"kwota nie jest liczbą skończoną: {wartosc}")
        return str(wartosc)
    # `datetime` jest podklasą `date`, więc jeden zapis obejmuje obie.
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    # Dziennik dostaje wiersz tabeli jako słownik kolumn. Wraca z niego tekst, więc odczyt słownika nie istnieje.
    if isinstance(wartosc, dict):
        return {_klucz(klucz): _do_wartosci(element, None) for klucz, element in wartosc.items()}
    if isinstance(wartosc, tuple):
        return [_do_wartosci(element, _typ_elementu(typ, indeks)) for indeks, element in enumerate(wartosc)]
    if dataclasses.is_dataclass(wartosc) and not isinstance(wartosc, type):
        # Slad importuje kodek, więc jego moduł bierze się dopiero tutaj, żeby przy imporcie nie było cyklu.
        from eliczydlo.silnik import slad

        if isinstance(wartosc, slad.Obliczenie):
            return slad.do_slownika(wartosc)
        return _do_pol(wartosc)
    raise ValueError(f"kodek nie obsługuje typu {type(wartosc).__name__}")


def _klucz(klucz: object) -> str:
    if not isinstance(klucz, str):
        raise ValueError(f"kodek nie obsługuje klucza typu {type(klucz).__name__}")
    return klucz


def _do_pol(obiekt: DataclassInstance) -> dict[str, object]:
    # Typy pól idą z adnotacji, bo unia zapisuje się inaczej niż jej pojedynczy człon.
    typy = typing.get_type_hints(type(obiekt))
    return {
        pole.name: _do_wartosci(getattr(obiekt, pole.name), typy[pole.name])
        for pole in dataclasses.fields(obiekt)
    }


def _do_unii(wartosc: object, czlony: tuple[object, ...]) -> dict[str, object]:
    # Znacznik to nazwa typu, więc po odczycie wiadomo, czy napis był datą.
    for czlon in czlony:
        if isinstance(czlon, type) and type(wartosc) is czlon:
            return {"typ": czlon.__name__, "wartosc": _do_wartosci(wartosc, czlon)}
    raise ValueError(f"kodek nie zapisze wartości typu {type(wartosc).__name__} w unii")


def _typ_elementu(typ: object, indeks: int) -> object:
    argumenty = typing.get_args(typ)
    if len(argumenty) == 2 and argumenty[1] is Ellipsis:
        return argumenty[0]
    return argumenty[indeks] if indeks < len(argumenty) else None


def _z_typu(typ: object, dane: object, gdzie: str) -> object:
    rodzic = typing.get_origin(typ)
    if rodzic in _UNIE:
        argumenty = typing.get_args(typ)
        czlony = tuple(czlon for czlon in argumenty if czlon is not type(None))
        if dane is None:
            if len(czlony) == len(argumenty):
                raise _blad(gdzie, "oczekiwano wartości, a nie null")
            return None
        if len(czlony) == 1:
            return _z_typu(czlony[0], dane, gdzie)
        return _z_unii(czlony, dane, gdzie)
    if typ is type(None):
        if dane is None:
            return None
        raise _blad(gdzie, "oczekiwano null")
    if typ is str:
        if isinstance(dane, str):
            return dane
        raise _blad(gdzie, "oczekiwano napisu")
    if typ is bool:
        if isinstance(dane, bool):
            return dane
        raise _blad(gdzie, "oczekiwano wartości logicznej")
    if typ is int:
        if isinstance(dane, int) and not isinstance(dane, bool):
            return dane
        raise _blad(gdzie, "oczekiwano liczby całkowitej")
    if typ is Decimal:
        if not isinstance(dane, str):
            raise _blad(gdzie, "kwota musi być napisem")
        try:
            wartosc = Decimal(dane)
        except InvalidOperation as blad:
            raise _blad(gdzie, f"nie jest kwotą: {dane!r}") from blad
        if not wartosc.is_finite():
            raise _blad(gdzie, f"kwota nie jest liczbą skończoną: {dane!r}")
        return wartosc
    if typ is date or typ is datetime:
        if not isinstance(dane, str):
            raise _blad(gdzie, "data musi być napisem")
        try:
            if typ is datetime:
                return datetime.fromisoformat(dane)
            return date.fromisoformat(dane)
        except ValueError as blad:
            raise _blad(gdzie, f"nie jest datą: {dane!r}") from blad
    if rodzic is tuple:
        if not isinstance(dane, list):
            raise _blad(gdzie, "oczekiwano listy")
        argumenty = typing.get_args(typ)
        if len(argumenty) == 2 and argumenty[1] is Ellipsis:
            return tuple(
                _z_typu(argumenty[0], element, f"{gdzie}[{i}]") for i, element in enumerate(dane)
            )
        if len(argumenty) != len(dane):
            raise _blad(gdzie, f"krotka ma {len(dane)} elementów, oczekiwano {len(argumenty)}")
        return tuple(
            _z_typu(typ_elementu, element, f"{gdzie}[{i}]")
            for i, (typ_elementu, element) in enumerate(zip(argumenty, dane, strict=True))
        )
    if isinstance(typ, type) and issubclass(typ, Enum):
        if not isinstance(dane, str):
            raise _blad(gdzie, "wartość wyliczenia musi być napisem")
        try:
            return typ[dane]
        except KeyError as blad:
            raise _blad(gdzie, f"nieznana nazwa wyliczenia {dane!r}") from blad
    if isinstance(typ, type) and dataclasses.is_dataclass(typ):
        # Ślad czyta się z własnej postaci, tak jak się zapisuje w `_do_wartosci`. Jego moduł bierze się tutaj, bo slad importuje kodek.
        from eliczydlo.silnik import slad

        if typ is slad.Obliczenie:
            return slad.z_slownika(dane)
        return _z_dataklase(typ, dane, gdzie)
    raise ValueError(f"{gdzie}: kodek nie obsługuje typu {typ!r}")


def _z_dataklase(typ: type[DataclassInstance], dane: object, gdzie: str) -> object:
    if not isinstance(dane, dict):
        raise _blad(gdzie, "oczekiwano obiektu")
    pola = dataclasses.fields(typ)
    nazwy = {pole.name for pole in pola}
    for klucz in dane:
        if klucz not in nazwy:
            raise _blad(gdzie, f"nieznane pole {klucz!r}")
    typy = typing.get_type_hints(typ)
    wartosci: dict[str, object] = {}
    for pole in pola:
        if pole.name not in dane:
            raise _blad(gdzie, f"brak pola {pole.name!r}")
        wartosci[pole.name] = _z_typu(typy[pole.name], dane[pole.name], f"{gdzie}.{pole.name}")
    konstruktor: Callable[..., object] = typ
    return konstruktor(**wartosci)


def _z_unii(czlony: tuple[object, ...], dane: object, gdzie: str) -> object:
    if not isinstance(dane, dict) or set(dane) != {"typ", "wartosc"}:
        raise _blad(gdzie, "wartość unii to obiekt z polami typ i wartosc")
    nazwa = dane["typ"]
    for czlon in czlony:
        if isinstance(czlon, type) and czlon.__name__ == nazwa:
            return _z_typu(czlon, dane["wartosc"], gdzie)
    raise _blad(gdzie, f"nieznany typ w unii: {nazwa!r}")


def _blad(gdzie: str, opis: str) -> ValueError:
    return ValueError(f"{gdzie}: {opis}")
