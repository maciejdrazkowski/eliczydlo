"""Dane wejściowe operacji: teksty z CLI, JSON albo formularza zamieniają się na polecenie.

Program zbiera wszystkie błędy pól naraz, żeby użytkownik poprawił je jednym przebiegiem.
Wartości powstają tylko z napisów. Liczba w JSON jest odmową, bo parser JSON zamienia ją
na liczbę zmiennoprzecinkową i gubi zapis kwoty.
"""

from __future__ import annotations

import dataclasses
import json
import re
import types
import typing
from datetime import date
from decimal import Decimal
from enum import Enum, auto
from typing import TYPE_CHECKING

from eliczydlo.silnik.kwoty import kwota_z_tekstu
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.wybor import Gdy

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from _typeshed import DataclassInstance

    from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia
    from eliczydlo.silnik.firma import Cechy

_KOD_BRAK = "operacje.brak_pola"
_KOD_ZLA_WARTOSC = "operacje.zla_wartosc"
_KOD_NIEZNANE = "operacje.nieznane_pole"
_KOD_LUKA = "operacje.luka_w_pozycjach"
_KOD_NIE_DOTYCZY = "operacje.pole_nie_dotyczy"
_KOD_JSON = "operacje.zly_json"

_CO_DALEJ_JSON = "Podaj obiekt JSON, w którym każda wartość jest napisem, np. {\"kwota\": \"1926.76\"}."
_CALKOWITA = re.compile(r"[+-]?[0-9]+")
_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# Kalendarz na stronie wpisuje dzień bez zer z przodu i z zerem, stąd jedna lub dwie cyfry.
_DATA_KALENDARZ = re.compile(r"([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})")
_MIESIAC = re.compile(r"([0-9]{4})-([0-9]{2})")
# Numer pozycji zapisuje się bez zer z przodu, inaczej „01” i „1” byłyby dwiema pozycjami.
_INDEKS = re.compile(r"0|[1-9][0-9]*")


class FormyDaty(Enum):
    """Jakie zapisy daty przyjmuje pole DATA. CLI i zdalne mają tylko RRRR-MM-DD, strona też kalendarz."""

    ISO = auto()
    KALENDARZ = auto()


def z_tekstow[D: DataclassInstance, W, R, P](
    op: Operacja[D, W, R, P],
    teksty: Mapping[str, str],
    pliki: Mapping[str, Plik],
    formy: FormyDaty = FormyDaty.ISO,
) -> D | tuple[OpisOdmowy, ...]:
    """Zamienia teksty pól na polecenie operacji albo zwraca wszystkie odmowy naraz."""
    bledy: list[OpisOdmowy] = []
    wynik = _wypelnij(op.polecenie, op.pola, teksty, pliki, "", bledy, formy)
    if bledy or wynik is None:
        return tuple(bledy)
    return wynik


def teksty_z_json[D, W, R, P](op: Operacja[D, W, R, P], tekst: str) -> dict[str, str]:
    """Czyta JSON z tekstami pól. Każda wartość musi być napisem, pierwsza zła wartość to odmowa."""
    try:
        dane: object = json.loads(tekst)
    except json.JSONDecodeError as blad:
        raise Odmowa(
            kod=_KOD_JSON,
            komunikat=f"Dane operacji „{op.nazwa}” nie są poprawnym JSON-em: {blad.msg}.",
            co_dalej=_CO_DALEJ_JSON,
        ) from None
    if not isinstance(dane, dict):
        raise Odmowa(
            kod=_KOD_JSON,
            komunikat=f"Dane operacji „{op.nazwa}” muszą być obiektem JSON.",
            co_dalej=_CO_DALEJ_JSON,
        )
    teksty: dict[str, str] = {}
    for klucz, wartosc in dane.items():
        if not isinstance(wartosc, str):
            raise Odmowa(
                kod=_KOD_JSON,
                komunikat=f"Pole „{klucz}” nie jest napisem.",
                co_dalej=f"Zapisz wartość pola „{klucz}” w cudzysłowie.",
                pole=klucz,
            )
        teksty[klucz] = wartosc
    return teksty


def na_teksty[D, W, R, P](op: Operacja[D, W, R, P], dane: D) -> tuple[tuple[str, str], ...]:
    """Odwrotność `z_tekstow` dla pól tekstowych. Pliki nie wchodzą do tej listy, bo nie są tekstem."""
    wynik: list[tuple[str, str]] = []
    _na_teksty(op.pola, dane, "", wynik)
    return tuple(wynik)


def sprawdz_pola[D, W, R, P](
    op: Operacja[D, W, R, P], dane: D, cechy: Cechy
) -> tuple[OpisOdmowy, ...]:
    """Pola z `gdy` przy cechach firmy: wymagane tam, gdzie dotyczą, i pusta wartość tam, gdzie nie dotyczą."""
    bledy: list[OpisOdmowy] = []
    _sprawdz_gdy(op.pola, dane, cechy, "", bledy)
    return tuple(bledy)


def _wypelnij[T: DataclassInstance](
    klasa: type[T],
    pola: tuple[PoleWejscia, ...],
    teksty: Mapping[str, str],
    pliki: Mapping[str, Plik],
    prefiks: str,
    bledy: list[OpisOdmowy],
    formy: FormyDaty,
) -> T | None:
    # Zwraca obiekt tylko wtedy, gdy ta część nie zebrała żadnej odmowy. Odmowy dopisuje do wspólnej listy.
    poczatek = len(bledy)
    hints: dict[str, object] = typing.get_type_hints(klasa)
    rozpakowane = {pole.nazwa: _rozpakuj(hints[pole.nazwa]) for pole in pola}
    krotki = {nazwa for nazwa, (_, typ) in rozpakowane.items() if typing.get_origin(typ) is tuple}
    plikowe = {nazwa for nazwa, (_, typ) in rozpakowane.items() if typ is Plik}
    tekstowe = set(rozpakowane) - krotki - plikowe

    proste, zagniezdzone = _rozdziel(teksty)
    proste_pliki, zagniezdzone_pliki = _rozdziel(pliki)
    # Klucz spoza deklaracji to błąd, a nie cicha strata: program nie zgaduje, do którego pola miał trafić.
    for klucz in proste:
        if klucz not in tekstowe:
            bledy.append(_nieznane(prefiks + klucz))
    for klucz in proste_pliki:
        if klucz not in plikowe:
            bledy.append(_nieznane(prefiks + klucz))
    for glowa, reszta in zagniezdzone.items():
        if glowa not in krotki:
            bledy.extend(_nieznane(f"{prefiks}{glowa}.{podklucz}") for podklucz in reszta)
    for glowa, reszta_pliku in zagniezdzone_pliki.items():
        if glowa not in krotki:
            bledy.extend(_nieznane(f"{prefiks}{glowa}.{podklucz}") for podklucz in reszta_pliku)

    # Pole z wartością domyślną w dataclassie nie jest wymagane: brak odpowiedzi to ta wartość, nie odmowa.
    # Takie pole pomija się w konstruktorze, więc dostaje wartość z deklaracji (np. `raz_dziennie: bool = False`).
    domyslne = {
        pole.name
        for pole in dataclasses.fields(klasa)
        if pole.default is not dataclasses.MISSING or pole.default_factory is not dataclasses.MISSING
    }
    wartosci: dict[str, object] = {}
    for pole in pola:
        nieobowiazkowe, typ = rozpakowane[pole.nazwa]
        nazwa = prefiks + pole.nazwa
        ma_domyslna = pole.nazwa in domyslne
        if pole.nazwa in krotki:
            pozycje = _pozycje(
                pole,
                typ,
                nieobowiazkowe or ma_domyslna,
                zagniezdzone.get(pole.nazwa, {}),
                zagniezdzone_pliki.get(pole.nazwa, {}),
                prefiks,
                bledy,
                formy,
            )
            if pozycje is not None or not ma_domyslna:
                wartosci[pole.nazwa] = pozycje
        elif pole.nazwa in plikowe:
            plik = proste_pliki.get(pole.nazwa)
            if plik is None and not nieobowiazkowe and not ma_domyslna:
                bledy.append(_brak(pole, nazwa))
            if plik is not None or not ma_domyslna:
                wartosci[pole.nazwa] = plik
        else:
            tekst = proste.get(pole.nazwa, "").strip()
            if tekst:
                try:
                    wartosci[pole.nazwa] = _zamien(typ, tekst, formy)
                except Odmowa as blad:
                    bledy.append(_opis_pola(blad, nazwa))
            elif not ma_domyslna:
                wartosci[pole.nazwa] = None
                if not nieobowiazkowe:
                    bledy.append(_brak(pole, nazwa))

    if len(bledy) != poczatek:
        return None
    konstruktor: Callable[..., T] = klasa
    return konstruktor(**wartosci)


def _pozycje(
    pole: PoleWejscia,
    typ: object,
    nieobowiazkowe: bool,
    teksty: Mapping[str, str],
    pliki: Mapping[str, Plik],
    prefiks: str,
    bledy: list[OpisOdmowy],
    formy: FormyDaty,
) -> tuple[object, ...] | None:
    nazwa = prefiks + pole.nazwa
    element = _klasa(_element_krotki(typ))
    grupy_tekstow = _po_indeksie(nazwa, teksty, bledy)
    grupy_plikow = _po_indeksie(nazwa, pliki, bledy)
    indeksy = sorted(set(grupy_tekstow) | set(grupy_plikow))
    if not indeksy:
        if not nieobowiazkowe:
            bledy.append(_brak(pole, nazwa))
        return None
    gotowe = [
        _wypelnij(
            element,
            pole.pozycje,
            grupy_tekstow.get(indeks, {}),
            grupy_plikow.get(indeks, {}),
            f"{nazwa}.{indeks}.",
            bledy,
            formy,
        )
        for indeks in indeksy
    ]
    # Luka w numerach znaczy, że pozycja zniknęła. Nie wolno jej po cichu przesunąć na miejsce następnej.
    brakujacy = next((i for i in range(indeksy[-1] + 1) if i not in indeksy), None)
    if brakujacy is not None:
        bledy.append(
            OpisOdmowy(
                kod=_KOD_LUKA,
                komunikat=f"Brakuje pozycji {brakujacy}. Pozycje numerujemy od 0 bez przerw.",
                co_dalej="Wpisz brakującą pozycję albo popraw numery, które przeskakują.",
                pole=f"{nazwa}.{brakujacy}",
                przepisy=(),
            )
        )
        return None
    if any(wartosc is None for wartosc in gotowe):
        return None
    return tuple(wartosc for wartosc in gotowe if wartosc is not None)


def _rozdziel[W](mapa: Mapping[str, W]) -> tuple[dict[str, W], dict[str, dict[str, W]]]:
    """Dzieli klucze `pole` od kluczy `pole.reszta`, żeby pozycje dostały własny zapis."""
    proste: dict[str, W] = {}
    zagniezdzone: dict[str, dict[str, W]] = {}
    for klucz, wartosc in mapa.items():
        glowa, kropka, reszta = klucz.partition(".")
        if kropka:
            zagniezdzone.setdefault(glowa, {})[reszta] = wartosc
        else:
            proste[klucz] = wartosc
    return proste, zagniezdzone


def _po_indeksie[W](nazwa: str, mapa: Mapping[str, W], bledy: list[OpisOdmowy]) -> dict[int, dict[str, W]]:
    grupy: dict[int, dict[str, W]] = {}
    for klucz, wartosc in mapa.items():
        indeks, kropka, podklucz = klucz.partition(".")
        if _INDEKS.fullmatch(indeks) is None or not kropka or not podklucz:
            bledy.append(_nieznane(f"{nazwa}.{klucz}"))
            continue
        grupy.setdefault(int(indeks), {})[podklucz] = wartosc
    return grupy


def _zamien(typ: object, tekst: str, formy: FormyDaty) -> object:
    """Zamienia napis na wartość typu z deklaracji. Złe napisy to `Odmowa` bez pola, pole dokłada wołający."""
    if typ is str:
        return tekst
    if typ is Decimal:
        return kwota_z_tekstu(tekst)
    if typ is int:
        if _CALKOWITA.fullmatch(tekst) is None:
            raise _zla(f"„{tekst}” nie jest liczbą całkowitą.", "Wpisz liczbę całkowitą, np. 12.")
        return int(tekst)
    if typ is date:
        data = data_z_tekstu(tekst, formy)
        if data is None:
            raise _zla(f"„{tekst}” nie jest datą.", co_dalej_daty(formy))
        return data
    if typ is Okres:
        okres = _okres(tekst)
        if okres is None:
            raise _zla(f"„{tekst}” nie jest miesiącem.", "Wpisz miesiąc w formie RRRR-MM, np. 2026-11.")
        return okres
    if typ is bool:
        # Dwa słowa zamiast wartości logicznej, bo tak wpisuje się wybór w CLI i w formularzu.
        match tekst.lower():
            case "tak":
                return True
            case "nie":
                return False
            case _:
                raise _zla(f"„{tekst}” nie jest ani tak, ani nie.", "Wpisz tak albo nie.")
    if isinstance(typ, type) and issubclass(typ, Enum):
        # Nazwa członka jest stała i zgodna z zapisem w kodeku, napis wyświetlany mógłby się zmienić.
        if tekst in typ.__members__:
            return typ[tekst]
        dozwolone = ", ".join(typ.__members__)
        raise _zla(f"„{tekst}” nie jest wartością tego pola.", f"Wpisz jedną z wartości: {dozwolone}.")
    raise ValueError(f"Wejście nie obsługuje pola typu {typ!r}.")


_CO_DALEJ_DATY = {
    FormyDaty.ISO: "Wpisz datę w formie RRRR-MM-DD, np. 2026-12-31.",
    FormyDaty.KALENDARZ: "Wpisz datę w formie DD.MM.RRRR albo RRRR-MM-DD, np. 31.12.2026.",
}


def co_dalej_daty(formy: FormyDaty) -> str:
    return _CO_DALEJ_DATY[formy]


def data_z_tekstu(tekst: str, formy: FormyDaty) -> date | None:
    """Data z napisu w przyjętej formie albo None. Niemożliwa data (31.02) też daje None."""
    if _DATA.fullmatch(tekst) is not None:
        rok, miesiac, dzien = tekst.split("-")
    elif formy is FormyDaty.KALENDARZ and (dopasowanie := _DATA_KALENDARZ.fullmatch(tekst)) is not None:
        dzien, miesiac, rok = dopasowanie.groups()
    else:
        return None
    try:
        return date(int(rok), int(miesiac), int(dzien))
    except ValueError:
        return None


def _okres(tekst: str) -> Okres | None:
    dopasowanie = _MIESIAC.fullmatch(tekst)
    if dopasowanie is None:
        return None
    rok, miesiac = int(dopasowanie.group(1)), int(dopasowanie.group(2))
    if rok < 1 or not 1 <= miesiac <= 12:
        return None
    return Okres.miesiac(rok, miesiac)


def _rozpakuj(hint: object) -> tuple[bool, object]:
    """Rozpakowuje `X | None` do `X` i mówi, czy pole może zostać puste."""
    if typing.get_origin(hint) in (types.UnionType, typing.Union):
        argumenty = typing.get_args(hint)
        bez_none = [argument for argument in argumenty if argument is not type(None)]
        if len(argumenty) == 2 and len(bez_none) == 1:
            return True, bez_none[0]
        raise ValueError(f"Wejście obsługuje tylko `X | None`, nie {hint!r}.")
    return False, hint


def _element_krotki(typ: object) -> object:
    argumenty = typing.get_args(typ)
    if typing.get_origin(typ) is not tuple or len(argumenty) != 2 or argumenty[1] is not Ellipsis:
        raise ValueError(f"Pozycje wymagają `tuple[X, ...]`, nie {typ!r}.")
    return argumenty[0]


def _klasa(obj: object) -> type[DataclassInstance]:
    # Pozycja jest dataklasą, bo `_wypelnij` czyta jej pola przez `dataclasses.fields`
    if not isinstance(obj, type) or not dataclasses.is_dataclass(obj):
        raise ValueError(f"Pozycja musi być dataklasą, nie {obj!r}.")
    return obj


def _zla(komunikat: str, co_dalej: str) -> Odmowa:
    return Odmowa(kod=_KOD_ZLA_WARTOSC, komunikat=komunikat, co_dalej=co_dalej)


def _brak(pole: PoleWejscia, nazwa: str) -> OpisOdmowy:
    return OpisOdmowy(
        kod=_KOD_BRAK,
        komunikat=f"Pole „{pole.etykieta}” jest wymagane.",
        co_dalej=f"Uzupełnij pole „{pole.etykieta}”.",
        pole=nazwa,
        przepisy=(),
    )


def _nieznane(nazwa: str) -> OpisOdmowy:
    return OpisOdmowy(
        kod=_KOD_NIEZNANE,
        komunikat=f"Nie ma pola „{nazwa}”.",
        co_dalej="Usuń to pole albo wpisz nazwę pola z deklaracji operacji.",
        pole=nazwa,
        przepisy=(),
    )


def _opis_pola(blad: Odmowa, nazwa: str) -> OpisOdmowy:
    return OpisOdmowy(
        kod=blad.kod,
        komunikat=blad.komunikat,
        co_dalej=blad.co_dalej,
        pole=nazwa,
        przepisy=(),
    )


def _na_teksty(pola: tuple[PoleWejscia, ...], dane: object, prefiks: str, wynik: list[tuple[str, str]]) -> None:
    for pole in pola:
        wartosc = getattr(dane, pole.nazwa)
        nazwa = prefiks + pole.nazwa
        if wartosc is None or isinstance(wartosc, Plik):
            continue
        if isinstance(wartosc, tuple):
            for indeks, element in enumerate(wartosc):
                _na_teksty(pole.pozycje, element, f"{nazwa}.{indeks}.", wynik)
            continue
        wynik.append((nazwa, _tekst(wartosc)))


def _tekst(wartosc: object) -> str:
    """Zapis pola, który `_zamien` czyta z powrotem tą samą wartością."""
    if isinstance(wartosc, Enum):
        return wartosc.name
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, Decimal):
        return format(wartosc, "f")
    if isinstance(wartosc, Okres):
        if wartosc != Okres.miesiac(wartosc.od.year, wartosc.od.month):
            raise ValueError(f"Okres {wartosc} nie jest miesiącem, a pole miesiąca go nie przyjmie.")
        return f"{wartosc.od:%Y-%m}"
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, int):
        return str(wartosc)
    if isinstance(wartosc, str):
        return wartosc
    raise ValueError(f"Wartości typu {type(wartosc).__name__} nie da się zapisać jako tekst pola.")


def _sprawdz_gdy(
    pola: tuple[PoleWejscia, ...], dane: object, cechy: Cechy, prefiks: str, bledy: list[OpisOdmowy]
) -> None:
    for pole in pola:
        wartosc = getattr(dane, pole.nazwa)
        nazwa = prefiks + pole.nazwa
        # Pole bez `gdy` dotyczy każdej firmy i jest opcjonalne, więc nie ma tu czego sprawdzać.
        if pole.gdy != Gdy():
            if pole.gdy.pasuje(cechy):
                if wartosc is None and not pole.nieobowiazkowe:
                    bledy.append(_brak(pole, nazwa))
            elif wartosc is not None:
                bledy.append(
                    OpisOdmowy(
                        kod=_KOD_NIE_DOTYCZY,
                        komunikat=f"Pole „{pole.etykieta}” nie dotyczy tej firmy.",
                        co_dalej=f"Usuń wartość pola „{pole.etykieta}”.",
                        pole=nazwa,
                        przepisy=(),
                    )
                )
        if isinstance(wartosc, tuple):
            for indeks, element in enumerate(wartosc):
                _sprawdz_gdy(pole.pozycje, element, cechy, f"{nazwa}.{indeks}.", bledy)
