"""Załącznik CIT-8/O do zeznania CIT-8 — tylko część o stratach z lat ubiegłych.

Program wpisuje tu odliczenie straty z art. 7 ust. 5 ustawy o CIT (sekcja B.2.3
załącznika, pozycje 120–140), bo tylko ono bierze się z programu. Inne odliczenia
i zwolnienia z załącznika zostają puste: człowiek wpisuje je w zeznaniu ręcznie,
a program ich nie liczy i nie zgaduje.

Element zwracany tutaj jest wstawiany do `Zalaczniki` zeznania CIT-8 i waliduje
się razem z nim (`podatki.cit8_xml.buduj_xml`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki.wzory_cit8 import WzorCit8

#: Najwyżej tyle rzędów mieści sekcja B.2.3 (pozycje 120–139, po cztery na rząd).
MAKS_RZEDOW = 5

_GROSZ = Decimal("0.01")
_ZERO = Decimal(0)


@dataclass(frozen=True)
class RzadStraty:
    """Jedna strata z lat ubiegłych w sekcji B.2.3 załącznika.

    `odliczona_wczesniej` to suma odliczeń tej straty w latach przed rokiem
    zeznania; zero oznacza pominięcie pozycji, zgodnie ze schematem."""

    rok_poniesienia: int
    poniesiona: Decimal
    odliczona_wczesniej: Decimal
    do_odliczenia: Decimal


def _kwota(wartosc: Decimal, nazwa: str) -> str:
    if wartosc < _ZERO or wartosc != wartosc.quantize(_GROSZ):
        raise PodatkiError(
            f"CIT-8/O, {nazwa}: kwota {wartosc} nie jest dodatnią kwotą w groszach.",
            kod="podatki.cit8o_kwota",
        )
    return format(wartosc.quantize(_GROSZ), "f")


def buduj_zalacznik(
    wzor: WzorCit8,
    *,
    okres_od: date,
    okres_do: date,
    rzedy: tuple[RzadStraty, ...],
) -> etree._Element:
    """Element `Zalacznik_CIT-8_O` z naglówkiem i sekcją B.2.3.

    Sumy zgodne z objaśnieniami schematu: poz. 140 to suma poz. 123, 127, 131, 135 i 139
    (do odliczenia w roku bieżącym); poz. 159 to suma poz. 98b, 140 i 157, czyli w tym
    zestawieniu poz. 140, bo poz. 98b i 157 są puste. Poz. 156–158, 164, 165 i 187 są
    wymagane przez schemat i wynoszą zero."""
    if not 1 <= len(rzedy) <= MAKS_RZEDOW:
        raise PodatkiError(
            f"CIT-8/O: zeznanie ma {len(rzedy)} rzędów straty, a sekcja B.2.3 mieści od 1 do {MAKS_RZEDOW}.",
            kod="podatki.cit8o_liczba_rzedow",
        )
    ns = wzor.przestrzen_nazw_cit8o

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    zalacznik = etree.Element(f"{{{ns}}}Zalacznik_CIT-8_O")
    naglowek = el(zalacznik, "Naglowek")
    el(naglowek, "KodFormularza", "CIT-8/O", kodSystemowy=wzor.kod_systemowy_cit8o, wersjaSchemy="2-0E")
    el(naglowek, "WariantFormularza", wzor.wariant_cit8o)
    el(naglowek, "OkresOd", okres_od.isoformat(), poz="P_4")
    el(naglowek, "OkresDo", okres_do.isoformat(), poz="P_5")

    szczegoly = el(zalacznik, "PozycjeSzczegolowe")
    suma_do_odliczenia = _ZERO
    for numer, rzad in enumerate(rzedy):
        baza = 120 + 4 * numer
        el(szczegoly, f"P_{baza}", str(rzad.rok_poniesienia))
        el(szczegoly, f"P_{baza + 1}", _kwota(rzad.poniesiona, "poniesiona strata"))
        if rzad.odliczona_wczesniej > _ZERO:
            el(szczegoly, f"P_{baza + 2}", _kwota(rzad.odliczona_wczesniej, "odliczona w latach ubiegłych"))
        el(szczegoly, f"P_{baza + 3}", _kwota(rzad.do_odliczenia, "do odliczenia w roku bieżącym"))
        suma_do_odliczenia += rzad.do_odliczenia

    suma = _kwota(suma_do_odliczenia, "suma straty do odliczenia")
    el(szczegoly, "P_140", suma)
    # Pozycje wymagane przez schemat, bez wpisu w tym zeznaniu: zero.
    for nazwa in ("P_156", "P_157", "P_158"):
        el(szczegoly, nazwa, "0.00")
    el(szczegoly, "P_159", suma)
    el(szczegoly, "P_164", "0.00")
    el(szczegoly, "P_165", "0.00")
    el(szczegoly, "P_187", "0.00")
    return zalacznik
