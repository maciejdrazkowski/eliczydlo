"""Kodek JSON silnika: format zapisu, odczyt i błędy programu."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

import pytest

from eliczydlo.silnik.kodek import do_json, z_json


class Rodzaj(Enum):
    ZWYKLY = 1
    SPECJALNY = 2


@dataclass(frozen=True, slots=True)
class Pozycja:
    kwota: Decimal
    termin: date
    rodzaj: Rodzaj
    chwila: datetime


@dataclass(frozen=True, slots=True)
class Pakiet:
    zeta: str
    pozycje: tuple[Pozycja, ...]
    alfa: Decimal | None
    uwaga: str | None


POZYCJA = Pozycja(
    Decimal("1000.50"), date(2026, 12, 31), Rodzaj.ZWYKLY, datetime(2026, 12, 31, 22, 58)
)
DRUGA_POZYCJA = Pozycja(
    Decimal("0.02"), date(2027, 1, 1), Rodzaj.SPECJALNY, datetime(2027, 1, 1)
)
PAKIET = Pakiet(
    zeta="ąę",
    pozycje=(POZYCJA, DRUGA_POZYCJA),
    alfa=Decimal("3.10"),
    uwaga=None,
)


def test_z_json_odtwarza_zagniezdzona_dataklase_po_do_json():
    assert z_json(Pakiet, do_json(PAKIET)) == PAKIET
    bez_wartosci = Pakiet(zeta="", pozycje=(), alfa=None, uwaga="ok")
    assert z_json(Pakiet, do_json(bez_wartosci)) == bez_wartosci


def test_do_json_klucze_w_kolejnosci_pol():
    dane = json.loads(do_json(PAKIET))
    assert list(dane) == ["zeta", "pozycje", "alfa", "uwaga"]
    assert list(dane["pozycje"][0]) == ["kwota", "termin", "rodzaj", "chwila"]


def test_do_json_zapisuje_kwote_date_i_enum_jako_napisy():
    assert json.loads(do_json(POZYCJA)) == {
        "kwota": "1000.50",
        "termin": "2026-12-31",
        "rodzaj": "ZWYKLY",
        "chwila": "2026-12-31T22:58:00",
    }


def test_z_json_nieznane_pole_to_blad_programu():
    dane = json.loads(do_json(POZYCJA))
    dane["zlo"] = 1
    with pytest.raises(ValueError, match="nieznane pole 'zlo'"):
        z_json(Pozycja, json.dumps(dane))


def test_z_json_brakujace_pole_to_blad_programu():
    dane = json.loads(do_json(POZYCJA))
    del dane["rodzaj"]
    with pytest.raises(ValueError, match="brak pola 'rodzaj'"):
        z_json(Pozycja, json.dumps(dane))


@dataclass(frozen=True, slots=True)
class Ustalenie:
    wartosc: date | bool | str


@pytest.mark.parametrize("wartosc", [date(2027, 6, 21), True, "2027-06-21"])
def test_unia_z_trzema_typami_wraca_tym_samym_typem(wartosc: date | bool | str) -> None:
    ustalenie = Ustalenie(wartosc)
    odczyt = z_json(Ustalenie, do_json(ustalenie))
    assert odczyt == ustalenie
    assert type(odczyt.wartosc) is type(wartosc)


def test_unia_z_nieznanym_typem_to_blad_programu() -> None:
    dane = json.loads(do_json(Ustalenie(True)))
    dane["wartosc"] = {"typ": "int", "wartosc": 1}
    with pytest.raises(ValueError, match="nieznany typ w unii: 'int'"):
        z_json(Ustalenie, json.dumps(dane))


def test_slownik_kolumn_wiersza_zapisuje_sie_w_kolejnosci_kluczy() -> None:
    # Taki słownik dostaje dziennik przy zapisie wiersza tabeli.
    wiersz = {"kwota_gr": 12300, "data": date(2026, 11, 3), "opis": None}
    assert do_json(wiersz) == '{"kwota_gr": 12300, "data": "2026-11-03", "opis": null}'


def test_slownik_z_kluczem_innym_niz_napis_to_blad_programu() -> None:
    with pytest.raises(ValueError, match="klucza typu int"):
        do_json({1: "a"})
