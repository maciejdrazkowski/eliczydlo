"""Kolumna listy może być polem wiersza albo właściwością z adnotacją zwrotu; inna nazwa to błąd deklaracji. Dane fikcyjne."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikLista
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.strona import operacje
from eliczydlo.strona.widok import RodzajKolumny


@dataclass(frozen=True, slots=True)
class Wiersz:
    id: int
    netto: Decimal
    dzien: date

    @property
    def kwota_brutto(self) -> Decimal:
        return self.netto * Decimal("1.23")

    @property
    def rodzaj(self) -> str:
        return "zwykły" if self.netto == 0 else "kwota"


@dataclass(frozen=True, slots=True)
class Lista:
    wiersze: tuple[Wiersz, ...]
    uwagi: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Rok:
    rok: str


def _lista(k: object, d: Rok) -> Lista:
    return Lista(wiersze=())


def _operacja(kolumny: tuple[KolumnaWyniku[Wiersz], ...]) -> Operacja:
    return Operacja(
        klucz="test.lista_wlasciwosci",
        nazwa="Lista testowa",
        opis="Dane wyłącznie testowe.",
        skutek=Skutek.ODCZYT,
        polecenie=Rok,
        wykonaj=_lista,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikLista(kolumny=kolumny, pusto="Pusto."),
    )


def _tabela(kolumny: tuple[KolumnaWyniku[Wiersz], ...]) -> object:
    wynik = Lista(wiersze=(Wiersz(id=1, netto=Decimal("10.00"), dzien=date(2026, 12, 31)),))
    return operacje.tabela_operacji(_operacja(kolumny), wynik, (), Rejestr(moduly=()))


def test_wlasciwosc_z_adnotacja_decimal_daje_rodzaj_kwoty() -> None:
    tabela = _tabela((KolumnaWyniku("kwota_brutto", "Brutto"),))
    assert tabela.kolumny[0].rodzaj is RodzajKolumny.KWOTA


def test_wlasciwosc_z_adnotacja_str_daje_rodzaj_tekstu() -> None:
    tabela = _tabela((KolumnaWyniku("rodzaj", "Rodzaj"),))
    assert tabela.kolumny[0].rodzaj is RodzajKolumny.TEKST


def test_pole_wiersza_dalej_daje_rodzaj_z_typu() -> None:
    tabela = _tabela((KolumnaWyniku("dzien", "Dzień"), KolumnaWyniku("netto", "Netto")))
    assert [kolumna.rodzaj for kolumna in tabela.kolumny] == [RodzajKolumny.DATA, RodzajKolumny.KWOTA]


def test_wlasciwosc_wiersza_rysuje_sie_w_komorce() -> None:
    tabela = _tabela((KolumnaWyniku("kwota_brutto", "Brutto"),))
    assert tabela.wiersze[0].komorki[0].tekst == "12,30 zł"


def test_nazwa_spoza_pol_i_wlasciwosci_to_valueerror() -> None:
    with pytest.raises(ValueError, match="nie jest polem ani właściwością"):
        _tabela((KolumnaWyniku("nieistniejaca", "Nie ma"),))
