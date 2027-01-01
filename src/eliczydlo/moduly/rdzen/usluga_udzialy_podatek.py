"""Usługa aportu i udziałów po przekształceniu: sprawdzenie kwot i liczby udziałów, liczenie reguł i tekst wyniku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_udzialy_podatek import (
    AportDochodPolecenie,
    AportWyrownaniePolecenie,
    WynikRozliczenia,
    ZbyciePolecenie,
)
from eliczydlo.moduly.rdzen.reguly_udzialy_podatek import (
    APORT_DOCHOD,
    APORT_WYROWNANIE,
    ZBYCIE_PO_PRZEKSZTALCENIU,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.udzialy_kwota",
    "rdzen.udzialy_liczba",
)

_GROSZ = Decimal("0.01")


def aport_dochod(k: Kontekst, polecenie: AportDochodPolecenie) -> WynikRozliczenia:
    kwoty: list[tuple[str, Decimal]] = [
        ("wartosc_rynkowa", polecenie.wartosc_rynkowa),
        ("podstawa_kosztu", polecenie.podstawa_kosztu),
        ("odpisy", polecenie.odpisy),
    ]
    if polecenie.wartosc_z_umowy is not None:
        kwoty.append(("wartosc_z_umowy", polecenie.wartosc_z_umowy))
    _sprawdz_kwoty(kwoty)
    obliczenie = _licz(k, APORT_DOCHOD, polecenie, polecenie.dzien)
    return WynikRozliczenia(obliczenie, _zdanie_dochodu(obliczenie))


def aport_wyrownanie(k: Kontekst, polecenie: AportWyrownaniePolecenie) -> WynikRozliczenia:
    _sprawdz_kwoty([("wartosc_wkladu", polecenie.wartosc_wkladu), ("wartosc_zbywcza", polecenie.wartosc_zbywcza)])
    obliczenie = _licz(k, APORT_WYROWNANIE, polecenie, polecenie.dzien)
    brakuje = obliczenie.kwota("brakuje").wartosc
    if brakuje == 0:
        zdanie = "Wkład nie jest zawyżony, nic nie trzeba wyrównać."
    else:
        # Różnica to ryzyko, a nie dług: program nie ustala, czy zawyżenie było znaczne.
        zdanie = (
            f"Wkład jest wyższy o {kwota_tekst(brakuje)} zł od wartości zbywczej. "
            "Wyrównanie odpowiadają solidarnie wspólnik i członkowie zarządu, którzy wiedzieli o zawyżeniu i zgłosili spółkę."
        )
    return WynikRozliczenia(obliczenie, zdanie)


def zbycie_po_przeksztalceniu(k: Kontekst, polecenie: ZbyciePolecenie) -> WynikRozliczenia:
    _sprawdz_kwoty(
        [
            ("przychod", polecenie.przychod),
            ("wartosc_podatkowa_majatku", polecenie.wartosc_podatkowa_majatku),
            ("wartosc_z_objecia", polecenie.wartosc_z_objecia),
        ]
    )
    _sprawdz_liczbe("udzialy_zbywane", polecenie.udzialy_zbywane)
    _sprawdz_liczbe("udzialy_razem", polecenie.udzialy_razem)
    obliczenie = _licz(k, ZBYCIE_PO_PRZEKSZTALCENIU, polecenie, polecenie.dzien)
    dochod = obliczenie.kwota("dochod").wartosc
    return WynikRozliczenia(obliczenie, f"Dochód ze zbycia: {kwota_tekst(dochod)} zł, wykazuje się go w PIT-38.")


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _zdanie_dochodu(obliczenie: Obliczenie) -> str:
    if obliczenie.ustalenie("zwolnienie").wartosc is True:
        return "Wkład jest zwolniony z PIT, dochodu nie ma."
    dochod = obliczenie.kwota("dochod").wartosc
    return f"Dochód z wkładu: {kwota_tekst(dochod)} zł, wykazuje się go w PIT-38."


def _sprawdz_kwoty(kwoty: list[tuple[str, Decimal]]) -> None:
    for pole, kwota in kwoty:
        # Kwota w złotych ma być nieujemna i mieć pełne grosze, bo program nie zaokrągla wkładu po cichu.
        if kwota < 0 or kwota != kwota.quantize(_GROSZ):
            raise Odmowa(
                "rdzen.udzialy_kwota",
                "Kwota nie może być ujemna i musi mieć pełne grosze.",
                "Popraw kwotę.",
                pole=pole,
            )


def _sprawdz_liczbe(pole: str, liczba: int) -> None:
    if liczba <= 0:
        raise Odmowa(
            "rdzen.udzialy_liczba",
            "Liczba udziałów musi być większa od zera.",
            "Popraw liczbę.",
            pole=pole,
        )
