"""Odpowiedzi formularza CIT na małej bazie: jeden czynny wiersz, pole bez odpowiedzi i odczyt tekstem."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path

import pytest

from eliczydlo.moduly.cit.dane import Temat
from eliczydlo.moduly.cit.odpowiedzi import czesciowe, odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.rdzen import baza_zapisy
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

RODZAJ = "cit.testowy"
OKRES = Okres(date(2026, 1, 1), date(2026, 12, 31))


class Tryb(Enum):
    PIERWSZY = 1
    DRUGI = 2


@dataclass(frozen=True, slots=True)
class OdpowiedziTestowe:
    tak: bool
    tryb: Tryb
    liczba: int
    dzien: date
    kurs: Decimal
    kwota: Decimal
    opcjonalne: bool | None


TEMAT = Temat("testowy", OdpowiedziTestowe, ("kwota",))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "odpowiedzi.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _odpowiedzi(liczba: int = 3, opcjonalne: bool | None = True) -> OdpowiedziTestowe:
    return OdpowiedziTestowe(
        tak=True,
        tryb=Tryb.DRUGI,
        liczba=liczba,
        dzien=date(2026, 5, 1),
        kurs=Decimal("4.2345"),
        kwota=Decimal("1250.50"),
        opcjonalne=opcjonalne,
    )


def test_dwa_zapisy_daja_jeden_czynny_wiersz(k: Kontekst) -> None:
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi(liczba=1))
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi(liczba=2))

    liczby = [
        wpis for wpis in baza_zapisy.oswiadczenia_czynne(k.conn) if wpis.rodzaj == RODZAJ and wpis.kod == "liczba"
    ]
    assert [wpis.wartosc for wpis in liczby] == ["2"]
    assert rdzen_zapisy.kwota_wpisana(k, RODZAJ, "kwota", OKRES) == Decimal("1250.50")
    kwoty = [wpis for rodzaj, wpis in baza_zapisy.kwoty_czynne(k.conn) if rodzaj == RODZAJ]
    assert len(kwoty) == 1


def test_odpowiedzi_wracaja_w_dataklasie(k: Kontekst) -> None:
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi())
    assert odpowiedzi(k, TEMAT, OKRES) == _odpowiedzi()


def test_pole_none_cofa_wiersz_bez_nowego(k: Kontekst) -> None:
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi(opcjonalne=True))
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi(opcjonalne=None))

    assert odpowiedzi(k, TEMAT, OKRES).opcjonalne is None
    czynne = [
        wpis for wpis in baza_zapisy.oswiadczenia_czynne(k.conn) if wpis.rodzaj == RODZAJ and wpis.kod == "opcjonalne"
    ]
    assert czynne == []


def test_brak_wiersza_w_polu_bez_none_to_odmowa_z_nazwa_pola(k: Kontekst) -> None:
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi())
    wpis = rdzen_zapisy.oswiadczenie(k, RODZAJ, "tak", OKRES)
    assert wpis is not None
    rdzen_zapisy.cofnij_oswiadczenie(k, wpis.id, "Test braku odpowiedzi.")

    with pytest.raises(Odmowa) as blad:
        odpowiedzi(k, TEMAT, OKRES)
    assert blad.value.kod == "cit.brak_odpowiedzi"
    assert blad.value.pole == "tak"


def test_czesciowe_zwraca_zapisane_wartosci_tekstem(k: Kontekst) -> None:
    zapisz_odpowiedzi(k, TEMAT, OKRES, _odpowiedzi(opcjonalne=None))

    wynik = czesciowe(k, TEMAT, OKRES)
    assert wynik["tak"] == "tak"
    assert wynik["tryb"] == "drugi"
    assert wynik["liczba"] == "3"
    assert wynik["dzien"] == "2026-05-01"
    assert wynik["kurs"] == "4.2345"
    assert wynik["opcjonalne"] is None
    assert Decimal(str(wynik["kwota"])) == Decimal("1250.50")
