"""Usługa odsetek za zwłokę: okresy bez odsetek, liczenie i wynik polecenia. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_odsetki import (
    DaneOdsetek,
    OkresBezOdsetek,
    PoliczOdsetki,
    RodzajStawki,
    WynikOdsetek,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki import ODSETKI
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("ordynacja.okres_bez_odsetek_poza",)


def okresy_do_liczenia(od: date, do: date, bez_odsetek: tuple[OkresBezOdsetek, ...]) -> tuple[Okres, ...]:
    """Dni zwłoki od `od` do `do` bez okresów, za które odsetek się nie nalicza.

    Okres leżący choć częściowo poza zwłoką to odmowa, bo nie wiadomo, co się z nim dzieje.
    """
    if do < od:
        return ()
    for numer, bez in enumerate(bez_odsetek):
        if bez.okres.od < od or bez.okres.do > do:
            raise Odmowa(
                "ordynacja.okres_bez_odsetek_poza",
                "Ten okres nie mieści się w czasie zwłoki.",
                "Popraw daty okresu.",
                pole=f"bez_odsetek.{numer}.okres",
            )
    czesci: list[Okres] = []
    poczatek = od
    # Okresy sortuje się i łączy, bo nakładające się okresy bez odsetek nie mogą odjąć dni dwa razy.
    for bez in sorted(bez_odsetek, key=lambda b: b.okres.od):
        if bez.okres.od > poczatek:
            czesci.append(Okres(poczatek, dzien_przed(bez.okres.od)))
        poczatek = max(poczatek, dzien_po(bez.okres.do))
    if poczatek <= do:
        czesci.append(Okres(poczatek, do))
    return tuple(czesci)


def odsetki_za_zwloke(
    k: Kontekst,
    kwota: Decimal,
    od: date,
    do: date,
    rodzaj: RodzajStawki = RodzajStawki.PODSTAWOWA,
    bez_odsetek: tuple[OkresBezOdsetek, ...] = (),
    surowe_wczesniej: Decimal = Decimal(0),
    odsetki_wczesniej: Decimal = Decimal(0),
) -> Obliczenie:
    """Odsetki za zwłokę za dni od `od` do `do` włącznie. `od` to dzień po terminie, `do` to dzień zapłaty."""
    okresy = okresy_do_liczenia(od, do, bez_odsetek)
    dane = DaneOdsetek(
        kwota=kwota,
        okresy=okresy,
        zaplata=do,
        rodzaj=rodzaj,
        surowe_wczesniej=surowe_wczesniej,
        odsetki_wczesniej=odsetki_wczesniej,
    )
    return policz_regule(ODSETKI, dane, cechy=k.firma.na_dzien(do), na_dzien=do, przepisy=k.przepisy)


def wynik_polecenia(k: Kontekst, polecenie: PoliczOdsetki) -> WynikOdsetek:
    # Termin to dzień, w którym podatek należało zapłacić, więc zwłoka zaczyna się dzień później.
    obliczenie = odsetki_za_zwloke(
        k,
        polecenie.kwota,
        dzien_po(polecenie.termin),
        polecenie.zaplata,
        polecenie.rodzaj,
        polecenie.bez_odsetek,
    )
    return WynikOdsetek(
        odsetki_surowe=obliczenie.kwota("odsetki_surowe").wartosc,
        odsetki_naliczone=obliczenie.kwota("odsetki_naliczone").wartosc,
        odsetki=obliczenie.kwota("odsetki").wartosc,
    )
