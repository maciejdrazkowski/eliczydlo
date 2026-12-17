"""Faktura VAT RR (art. 116 ustawy o VAT): nabycie produktów rolnych od rolnika ryczałtowego.

Moduł bez bazy: zwrot podatku, termin wystawienia i decyzja o prawie do odliczenia z art. 116 ust. 6.
Numeracja, zapis i księgowanie należą do `uslugi.vat_rr`.

Zwrot liczy się od wartości netto produktów (bez zwrotu): stawka z art. 115 ust. 2 i art. 116 ust. 2
pkt 9–10 jest procentem tej wartości, a nabywca płaci rolnikowi netto plus zwrot. Zaokrąglenie do grosza
idzie w górę od połowy grosza (art. 116 ust. 2c)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError

GROSZ = Decimal("0.01")

#: Art. 116 ust. 5b: faktura VAT RR wystawiana najpóźniej 7. dnia od dnia nabycia produktów rolnych.
DNI_NA_WYSTAWIENIE = 7

FORMY_ZAPLATY = ("przelew", "gotowka")


@dataclass(frozen=True)
class Zwrot:
    netto: Decimal
    kwota: Decimal
    brutto: Decimal


def zwrot(netto: Decimal, stawka: Decimal) -> Zwrot:
    """Zwrot zryczałtowany z wartości netto i stawki z rejestru reguł (ułamek, np. 0,07)."""
    kwota = (netto * stawka).quantize(GROSZ, rounding=ROUND_HALF_UP)
    return Zwrot(netto=netto, kwota=kwota, brutto=netto + kwota)


def najpozniej_wystawiona(data_nabycia: date) -> date:
    return data_nabycia + timedelta(days=DNI_NA_WYSTAWIENIE)


def numer(rok: int, numer_kolejny: int) -> str:
    return f"RR/{rok}/{numer_kolejny:04d}"


def znormalizuj_rachunek(tekst: str) -> str:
    """Numer NRB z 26 cyframi, bez spacji i myślników. Zły zapis to odmowa, nie zgadywanie."""
    czysty = tekst.replace(" ", "").replace("-", "")
    if len(czysty) != 26 or not czysty.isdigit():
        raise NieprawidloweDaneError(
            f"Rachunek {tekst!r} nie jest numerem NRB z 26 cyframi.", kod="rr.rachunek_zle_dane"
        )
    return czysty


@dataclass(frozen=True)
class DecyzjaOdliczenia:
    ma_prawo: bool
    #: Przepis i powód, który trafia do listy faktur RR i do wydruku.
    powod: str


def decyzja_odliczenia(
    *,
    zwiazane_z_dostawa: bool,
    forma: str,
    rachunek_zaplaty: str | None,
    rachunek_rolnika: str | None,
) -> DecyzjaOdliczenia:
    """Czy zwrot zwiększa podatek naliczony nabywcy (art. 116 ust. 6).

    Warunek 1 to nabycie związane z dostawą opodatkowaną, a warunek 2 to zapłata
    na rachunek bankowy rolnika, z zwrotem włącznie. Warunek 3 (numer i data faktury
    w dokumencie zapłaty) spełnia przelew z tytułem zawierającym numer RR; program
    tego nie weryfikuje, bo nie widzi treści przelewu.

    Termin zapłaty nie jest warunkiem: ustawa go nie wprowadza, więc zapłata po dłuższym
    czasie nie odbiera prawa, o ile spełnione są warunki z ust. 6."""
    if not zwiazane_z_dostawa:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="nabycie niezwiązane z dostawą opodatkowaną (art. 116 ust. 6 pkt 1 ustawy o VAT)",
        )
    if forma == "gotowka":
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="zapłata gotówką, nie na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    if rachunek_rolnika is None:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="rolnik nie ma zapisanego rachunku bankowego, więc zapłata nie może na niego trafić (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    if rachunek_zaplaty != rachunek_rolnika:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="zapłata nie na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    return DecyzjaOdliczenia(
        ma_prawo=True,
        powod="zapłata na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT), zwrot w okresie zapłaty",
    )
