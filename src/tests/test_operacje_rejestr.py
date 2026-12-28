"""Rejestr opisów operacji (`klienci/operacje`): każdy klucz to istniejąca ścieżka
polecenia CLI, każdy zapis to adapter z `klienci/polecenia.py` zarejestrowany w
`zdalne.ZAPISY`, a brak operacji i brak podglądu są odmową z kodem."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import operacje, polecenia, zdalne

_KLUCZE_Z_REJESTRU = (
    "kpir zaksieguj zakup",
    "ksef pomin",
    "bank rozstrzygnij",
    "bank propozycje zatwierdz",
    "bank propozycje odrzuc",
)


def _sciezki_cli() -> set[str]:
    """Ścieżki poleceń z drzewa argparse w `__main__.py`.

    Parser buduje się wewnątrz `_uruchom`, więc nie da się go zaimportować bez
    uruchomienia programu. Zamiast tego idziemy po przypisaniach w kolejności
    źródła: `X = Y.add_subparsers(...)` daje grupę poleceń o ścieżce parsera Y,
    a `X = G.add_parser("nazwa", ...)` daje parser o ścieżce grupy G plus nazwa."""
    zrodlo = (Path(eliczydlo.__file__).parent / "__main__.py").read_bytes().decode("utf-8")
    przypisania = sorted(
        (
            wezel
            for wezel in ast.walk(ast.parse(zrodlo))
            if isinstance(wezel, ast.Assign)
            and len(wezel.targets) == 1
            and isinstance(wezel.targets[0], ast.Name)
            and isinstance(wezel.value, ast.Call)
        ),
        key=lambda wezel: wezel.lineno,
    )
    wiazania: dict[str, tuple[str, tuple[str, ...]]] = {}
    sciezki: set[str] = set()
    for wezel in przypisania:
        cel = wezel.targets[0]
        assert isinstance(cel, ast.Name)
        nazwa = cel.id
        wywolanie = wezel.value
        assert isinstance(wywolanie, ast.Call)
        funkcja = wywolanie.func
        if isinstance(funkcja, ast.Attribute) and funkcja.attr == "ArgumentParser":
            wiazania[nazwa] = ("parser", ())
            continue
        if not (isinstance(funkcja, ast.Attribute) and isinstance(funkcja.value, ast.Name)):
            continue
        odbiorca = wiazania.get(funkcja.value.id)
        if odbiorca is None:
            continue
        rodzaj, sciezka = odbiorca
        if funkcja.attr == "add_subparsers" and rodzaj == "parser":
            wiazania[nazwa] = ("grupa", sciezka)
        elif funkcja.attr == "add_parser" and rodzaj == "grupa":
            argument = wywolanie.args[0]
            assert isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            nowa = (*sciezka, argument.value)
            wiazania[nazwa] = ("parser", nowa)
            sciezki.add(" ".join(nowa))
    return sciezki


def test_rejestr_zawiera_operacje_z_paczki_i_karty():
    klucze = {opis.klucz for opis in operacje.wszystkie()}
    assert set(_KLUCZE_Z_REJESTRU) <= klucze


def test_kazdy_klucz_to_istniejaca_sciezka_cli():
    sciezki = _sciezki_cli()
    for opis in operacje.wszystkie():
        assert opis.klucz in sciezki, opis.klucz


def test_kazdy_zapis_to_adapter_w_polecenia_i_w_zdalne_zapisy():
    for opis in operacje.wszystkie():
        adapter = getattr(polecenia, opis.zapis, None)
        assert inspect.isfunction(adapter), opis.zapis
        assert opis.zapis in zdalne.ZAPISY, opis.zapis


def test_nieznana_operacja_to_odmowa_z_kodem():
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        operacje.operacja("nie ma takiej")
    assert wyjatek.value.kod == "operacje.nieznana"


def test_podglad_operacji_bez_podgladu_to_odmowa_z_kodem():
    # Odmowa przychodzi przed dotknięciem bazy i konfiguracji, więc nie są potrzebne.
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        operacje.podglad(None, None, klucz="ksef pomin", argumenty={}, kontekst=None)
    assert wyjatek.value.kod == "operacje.bez_podgladu"
