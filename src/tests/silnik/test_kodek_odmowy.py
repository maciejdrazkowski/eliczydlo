"""Kodek odmawia wartości spoza kontraktu: NaN, liczby zmiennoprzecinkowej jako kwoty i wartości logicznej jako liczby."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

import pytest

from eliczydlo.silnik.kodek import do_json, z_json


class Rodzaj(Enum):
    ZWYKLY = 1


@dataclass(frozen=True, slots=True)
class Kwota:
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class Licznik:
    ile: int


@dataclass(frozen=True, slots=True)
class Flaga:
    aktywna: bool


@dataclass(frozen=True, slots=True)
class Ustalenie:
    wartosc: date | bool


@dataclass(frozen=True, slots=True)
class Termin:
    dzien: date


@dataclass(frozen=True, slots=True)
class Wybor:
    rodzaj: Rodzaj


@dataclass(frozen=True, slots=True)
class Para:
    lewa: tuple[int, int]


@pytest.mark.parametrize(
    ("typ", "tekst", "komunikat"),
    [
        pytest.param(Kwota, '{"kwota": "NaN"}', "nie jest liczbą skończoną", id="nan"),
        pytest.param(Kwota, '{"kwota": "-Infinity"}', "nie jest liczbą skończoną", id="minus-nieskonczonosc"),
        pytest.param(Kwota, '{"kwota": 1000.5}', "kwota musi być napisem", id="liczba-zmiennoprzecinkowa"),
        pytest.param(Kwota, '{"kwota": "12,50"}', "nie jest kwotą", id="napis-nie-kwota"),
        pytest.param(Licznik, '{"ile": true}', "oczekiwano liczby całkowitej", id="wartosc-logiczna-jako-liczba"),
        pytest.param(Licznik, '{"ile": 1.0}', "oczekiwano liczby całkowitej", id="liczba-zmiennoprzecinkowa"),
        pytest.param(Flaga, '{"aktywna": 1}', "oczekiwano wartości logicznej", id="liczba-jako-wartosc-logiczna"),
        pytest.param(Ustalenie, '{"wartosc": null}', "oczekiwano wartości, a nie null", id="null-w-unii-bez-null"),
        pytest.param(Termin, '{"dzien": "2027-02-30"}', "nie jest datą", id="nieistniejaca-data"),
        pytest.param(Termin, '{"dzien": 20270230}', "data musi być napisem", id="liczba-jako-data"),
        pytest.param(Wybor, '{"rodzaj": "NIEZNANY"}', "nieznana nazwa wyliczenia", id="nieznane-wyliczenie"),
        pytest.param(Para, '{"lewa": [1, 2, 3]}', "krotka ma 3 elementów, oczekiwano 2", id="krotka-zla-dlugosc"),
    ],
)
def test_z_json_odmawia_wartosci_spoza_kontraktu(typ: type, tekst: str, komunikat: str) -> None:
    with pytest.raises(ValueError, match=komunikat):
        z_json(typ, tekst)


@pytest.mark.parametrize(
    ("obiekt", "komunikat"),
    [
        pytest.param(Kwota(Decimal("NaN")), "nie jest liczbą skończoną", id="nan"),
        pytest.param(Kwota(Decimal("Infinity")), "nie jest liczbą skończoną", id="nieskonczonosc"),
        pytest.param(Kwota(1.5), "kodek nie obsługuje typu float", id="liczba-zmiennoprzecinkowa"),
    ],
)
def test_do_json_odmawia_kwoty_spoza_kontraktu(obiekt: object, komunikat: str) -> None:
    with pytest.raises(ValueError, match=komunikat):
        do_json(obiekt)
