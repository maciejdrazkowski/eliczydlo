"""Operacje małego podatnika i metody kasowej: klucze, skutki, pola i cofnięcie zgodne z tabelą N04-1-5."""

from __future__ import annotations

from eliczydlo.moduly.vat.operacje_kasowa import OPERACJE
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek


def _operacja(klucz: str) -> Operacja[object, object, object, object]:
    for operacja in OPERACJE:
        if operacja.klucz == klucz:
            return operacja
    raise AssertionError(f"Brak operacji {klucz}.")


def test_operacje_kasowe_maja_klucze_z_tabeli() -> None:
    assert {operacja.klucz for operacja in OPERACJE} == {
        "vat.maly_podatnik",
        "vat.kasowa_obowiazek",
        "vat.sprzedaz_brutto_zapisz",
    }


def test_maly_podatnik_to_odczyt_z_polami_rok_i_rodzaj() -> None:
    operacja = _operacja("vat.maly_podatnik")
    assert operacja.skutek is Skutek.ODCZYT
    assert [pole.nazwa for pole in operacja.pola] == ["rok", "rodzaj"]


def test_kasowa_obowiazek_to_odczyt_z_pozycjami_wplat() -> None:
    operacja = _operacja("vat.kasowa_obowiazek")
    assert operacja.skutek is Skutek.ODCZYT
    assert [pole.nazwa for pole in operacja.pola] == ["wydanie", "nabywca_nip", "brutto", "wplaty", "dzien"]
    wplaty = next(pole for pole in operacja.pola if pole.nazwa == "wplaty")
    assert [pozycja.nazwa for pozycja in wplaty.pozycje] == ["id", "dzien", "kwota"]


def test_sprzedaz_brutto_zapisz_ma_cofniecie_wpisu_i_pola_rok_rodzaj_kwota() -> None:
    operacja = _operacja("vat.sprzedaz_brutto_zapisz")
    assert operacja.skutek is Skutek.ZAPIS
    assert operacja.cofniecie == "Wpis cofniesz przyciskiem „Cofnij wpis”."
    pola: tuple[PoleWejscia, ...] = operacja.pola
    assert [pole.nazwa for pole in pola] == ["rok", "rodzaj", "kwota"]
