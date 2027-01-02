"""Straże ekranów: świeże dane po powrocie (C239) i data niezależna od zegara przy zapisie (C330).

Dane są fikcyjne. Test daty bierze prawdziwe operacje z rejestru programu, a nie atrapy.
"""

from __future__ import annotations

import types
import typing
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import eliczydlo.strona as pakiet_strony
from eliczydlo.operacje.deklaracja import PoleWejscia, Skutek, typy_pol
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.aplikacja import NaglowkiIBledy
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import PlainTextResponse
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Dwa zegary z opisu: data z podstawienia nie może zależeć od tego, który dzień jest dziś
ZEGARY_PODSTAWIENIA: tuple[datetime, ...] = (
    datetime(2031, 3, 17, 12, 0, tzinfo=UTC),
    datetime(2032, 8, 9, 12, 0, tzinfo=UTC),
)


def _klient() -> TestClient:
    app = FastAPI()

    @app.get("/op/przyklad")
    def przyklad() -> PlainTextResponse:
        return PlainTextResponse("ok")

    @app.get("/statyczne/plik.txt")
    def plik() -> PlainTextResponse:
        return PlainTextResponse("ok")

    return TestClient(NaglowkiIBledy(app))


def test_odpowiedz_poza_plikami_statycznymi_ma_no_store() -> None:
    odpowiedz = _klient().get("/op/przyklad")
    assert odpowiedz.headers["cache-control"] == "no-store"


def test_plik_statyczny_nie_dostaje_no_store() -> None:
    odpowiedz = _klient().get("/statyczne/plik.txt")
    assert "cache-control" not in odpowiedz.headers


def test_csp_zostaje_przy_kazdej_odpowiedzi() -> None:
    assert "content-security-policy" in _klient().get("/op/przyklad").headers


def test_htmx_nie_trzyma_historii_przy_powrocie() -> None:
    # Bez tego ustawienia HTMX przy „wstecz” pokazuje kopię z pamięci, a nie świeży ekran
    szablon = (Path(pakiet_strony.__file__).parent / "szablony" / "baza.html").read_text(encoding="utf-8")
    assert '"historyCacheSize":0' in szablon


def _bez_none(typ: object) -> object:
    # `X | None` ma te same pola co `X`, bo brak wartości nie zmienia tego, co dataklasa opisuje
    argumenty = tuple(argument for argument in typing.get_args(typ) if argument is not type(None))
    if typing.get_origin(typ) in (typing.Union, types.UnionType) and len(argumenty) == 1:
        return argumenty[0]
    return typ


def _pola_dat(klasa: type, pola: tuple[PoleWejscia, ...], prefiks: str) -> Iterator[tuple[str, Callable[[Kontekst], str]]]:
    typy = typy_pol(klasa)
    for pole in pola:
        klucz = f"{prefiks}{pole.nazwa}"
        typ = typy[pole.nazwa]
        if pole.pozycje:
            # `tuple[X, ...]` opisuje pola X, a pojedyncza dataklasa (np. adres) ma pola tak samo jak lista pozycji
            bez_none = _bez_none(typ)
            if typing.get_origin(bez_none) is tuple:
                elementy = typing.cast(type, typing.get_args(bez_none)[0])
                yield from _pola_dat(elementy, pole.pozycje, f"{klucz}.0.")
            else:
                yield from _pola_dat(typing.cast(type, bez_none), pole.pozycje, f"{klucz}.")
        elif typ in (date, date | None) and pole.podstaw is not None:
            yield klucz, pole.podstaw


def test_data_z_podstaw_nie_zalezy_od_zegara(tmp_path: Path) -> None:
    kontekst = kontekst_testowy(baza_testowa(tmp_path / "baza.sqlite"))
    bledy: list[str] = []
    for op in REJESTR.wszystkie():
        if op.skutek is Skutek.ODCZYT:
            continue
        for klucz, podstaw in _pola_dat(op.polecenie, op.pola, ""):
            wartosci: list[str] = []
            odmowa = False
            for chwila in ZEGARY_PODSTAWIENIA:
                try:
                    wartosci.append(podstaw(replace(kontekst, zegar=Zegar(staly=chwila))))
                except Odmowa:
                    # Odmowa z podstaw przechodzi, bo wtedy człowiek wpisuje datę sam
                    odmowa = True
                    break
            if not odmowa and len(set(wartosci)) > 1:
                bledy.append(f"{op.klucz}, pole {klucz}: {wartosci}")
    assert bledy == []
