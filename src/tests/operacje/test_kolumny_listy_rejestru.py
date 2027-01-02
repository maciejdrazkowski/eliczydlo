"""Kolumny każdej listy w prawdziwym rejestrze: kolumna ma pole albo właściwość wiersza i rodzaj zgodny z typem. Dane fikcyjne."""

from __future__ import annotations

import dataclasses
import inspect
import types
import typing
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.operacje.deklaracja import KolumnaWyniku, WynikLista
from eliczydlo.operacje.rejestr import REJESTR, OperacjaRejestru
from eliczydlo.silnik.slad import Kwota
from eliczydlo.strona.operacje import _klasa_wiersza, _rodzaj_kolumny
from eliczydlo.strona.widok import RodzajKolumny


def _bez_none(adnotacja: object) -> object:
    argumenty = [arg for arg in typing.get_args(adnotacja) if arg is not type(None)]
    if typing.get_origin(adnotacja) in (typing.Union, types.UnionType) and len(argumenty) == 1:
        return argumenty[0]
    return adnotacja


def _adnotacja(klasa: type, nazwa: str) -> object:
    # Niezależnie od strony: pole dataklasy albo właściwość z adnotacją zwrotu
    if nazwa in {pole.name for pole in dataclasses.fields(klasa)}:
        return typing.get_type_hints(klasa)[nazwa]
    atrybut = inspect.getattr_static(klasa, nazwa, None)
    assert isinstance(atrybut, property), f"{klasa.__name__} nie ma pola ani właściwości {nazwa}"
    assert atrybut.fget is not None, f"{klasa.__name__}.{nazwa} nie ma odczytu"
    zwrot = typing.get_type_hints(atrybut.fget).get("return")
    assert zwrot is not None, f"{klasa.__name__}.{nazwa} nie ma adnotacji zwrotu"
    return zwrot


def _oczekiwany_rodzaj(adnotacja: object) -> RodzajKolumny:
    typ = _bez_none(adnotacja)
    if typ is Decimal or typ is Kwota:
        return RodzajKolumny.KWOTA
    if typ is int:
        return RodzajKolumny.LICZBA
    if typ is date:
        return RodzajKolumny.DATA
    return RodzajKolumny.TEKST


def _kolumna(op: OperacjaRejestru, nazwa: str) -> KolumnaWyniku[object]:
    assert isinstance(op.wynik, WynikLista)
    for kolumna in (*op.wynik.kolumny, *op.wynik.panel):
        if kolumna.nazwa == nazwa:
            return kolumna
    raise AssertionError(f"{op.klucz} nie ma kolumny {nazwa}")


def _pary_kolumn() -> list[tuple[str, str]]:
    pary: list[tuple[str, str]] = []
    for op in REJESTR.wszystkie():
        if isinstance(op.wynik, WynikLista):
            pary.extend((op.klucz, kolumna.nazwa) for kolumna in (*op.wynik.kolumny, *op.wynik.panel))
    return pary


PARY = _pary_kolumn()


def test_rejestr_ma_listy_z_kolumnami() -> None:
    # Bez tego sprawdzenie niżej przeszłoby po pustej liście, więc musi być co sprawdzać
    assert PARY, "w rejestrze nie ma żadnej kolumny listy"
    assert ("pcc.czynnosci", "rodzaj") in PARY


@pytest.mark.parametrize(("klucz", "nazwa"), PARY)
def test_kolumna_listy_ma_pole_albo_wlasciwosc_wiersza(klucz: str, nazwa: str) -> None:
    klasa = _klasa_wiersza(REJESTR.operacja(klucz))
    _adnotacja(klasa, nazwa)


@pytest.mark.parametrize(("klucz", "nazwa"), PARY)
def test_rodzaj_kolumny_zgodny_z_typem_pola_wiersza(klucz: str, nazwa: str) -> None:
    op = REJESTR.operacja(klucz)
    klasa = _klasa_wiersza(op)
    kolumna = _kolumna(op, nazwa)
    oczekiwany = _oczekiwany_rodzaj(_adnotacja(klasa, nazwa))
    # Kolumna statusu (STAN) pokazuje tekst z tonem, więc dla pola tekstowego jej rodzaj idzie z deklaracji.
    if kolumna.rodzaj is RodzajKolumny.STAN and oczekiwany is RodzajKolumny.TEKST:
        oczekiwany = RodzajKolumny.STAN
    assert _rodzaj_kolumny(kolumna, klasa) == oczekiwany
