"""Zapis składu wspólników: każda wartość Opodatkowanie ma nazwę w polu, a forma niemożliwa dla wspólnika daje odmowę."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.operacje_osoby import OPERACJE_OSOB
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SPOLKA_CYWILNA_KPIR = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NAZWY_OPODATKOWANIA = {
    Opodatkowanie.SKALA: "Skala podatkowa",
    Opodatkowanie.LINIOWY: "Podatek liniowy",
    Opodatkowanie.RYCZALT: "Ryczałt",
    Opodatkowanie.CIT: "CIT",
    Opodatkowanie.CIT_ESTONSKI: "CIT estoński",
    Opodatkowanie.U_WSPOLNIKOW: "U wspólników",
}


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "operacje-osoby-formy.sqlite")
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=SPOLKA_CYWILNA_KPIR),),
    )
    yield replace(kontekst_testowy(conn), firma=firma)
    conn.close()


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def test_pole_formy_ma_nazwy_wszystkich_wartosci() -> None:
    operacja = next(op for op in OPERACJE_OSOB if op.klucz == "rdzen.wspolnik_zapisz")
    wspolnicy = next(pole for pole in operacja.pola if pole.nazwa == "wspolnicy")
    forma = next(pole for pole in wspolnicy.pozycje if pole.nazwa == "forma")
    assert dict(forma.nazwy) == NAZWY_OPODATKOWANIA
    assert {kod for kod, _ in forma.nazwy} == set(Opodatkowanie)


@pytest.mark.parametrize("forma", [Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI, Opodatkowanie.U_WSPOLNIKOW])
def test_usluga_odrzuca_forme_niemozliwa_dla_wspolnika(k: Kontekst, forma: Opodatkowanie) -> None:
    anna = _osoba(k, "Anna", "85030700009")
    beata = _osoba(k, "Beata", "44051401458")
    with pytest.raises(Odmowa) as blad:
        ustaw_wspolnikow(
            k,
            UstawWspolnikow(
                od=date(2026, 1, 1),
                wspolnicy=(
                    UdzialWspolnika(osoba_id=anna, licznik=1, mianownik=2, forma=forma),
                    UdzialWspolnika(osoba_id=beata, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
                ),
            ),
        )
    assert blad.value.kod == "firma.wspolnik_nieobslugiwany"
    assert blad.value.pole == "wspolnicy.0.forma"
