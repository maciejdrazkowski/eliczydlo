"""Reguły czynności w zawieszeniu i po końcu działalności: czy wolno wykonać czynność w danym stanie firmy."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_czynnosc import CzynnoscFirmy, DaneCzynnosci, StanDzialalnosci
from eliczydlo.moduly.rdzen.podstawy_czynnosc import (
    PP_25_1,
    PP_25_2_1,
    PP_25_2_2,
    PP_25_2_3,
    PP_25_2_5,
    PP_25_2_6,
    PP_26,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Przepisy o czynnościach w zawieszeniu działają od 7.02.2024, więc wcześniej reguły nie ma.
OD = date(2024, 2, 7)

KODY_ODMOW: tuple[str, ...] = ("rdzen.spolka_wykreslona",)

_OPIS_DZIALA = "Firma działa, więc czynność jest dozwolona."
_OPIS_PRZED = "Działalność jeszcze się nie zaczęła, więc zakaz zawieszenia jej nie dotyczy."
_OPIS_ZAWIESZONA_ZAKAZ = "W zawieszeniu nie wolno wykonywać działalności ani osiągać bieżących przychodów."
_OPIS_ZAWIESZONA_WOLNO = "Ta czynność jest wymieniona w art. 25 ust. 2, więc w zawieszeniu wolno ją wykonać."
_OPIS_CEIDG_ZAKAZ = "Po wykreśleniu z CEIDG osoba fizyczna nie może wykonywać działalności gospodarczej."
_OPIS_CEIDG_WOLNO = "Po końcu wolno rozliczać rzeczy sprzed końca. Art. 26 zakazuje tylko wykonywania działalności."


def czynnosc_ceidg(r: Rachunek, d: DaneCzynnosci) -> Obliczenie:
    if d.stan is StanDzialalnosci.ZAKONCZONA:
        return _po_koncu_ceidg(r, d.czynnosc)
    return _w_trakcie(r, d)


def czynnosc_krs(r: Rachunek, d: DaneCzynnosci) -> Obliczenie:
    # Spółka z o.o. wykreślona z KRS przestaje istnieć, więc nie ma czynności, którą można by ocenić.
    if d.stan is StanDzialalnosci.ZAKONCZONA:
        raise Odmowa(
            "rdzen.spolka_wykreslona",
            "Spółka wykreślona z KRS nie istnieje.",
            "Sprawdź datę czynności.",
            pole="czynnosc",
        )
    return _w_trakcie(r, d)


def _w_trakcie(r: Rachunek, d: DaneCzynnosci) -> Obliczenie:
    match d.stan:
        case StanDzialalnosci.PRZED_ROZPOCZECIEM:
            r.ustal("przed_rozpoczeciem", "Przed rozpoczęciem działalności", True, _OPIS_PRZED, ())
            return _dozwolona(r, True, _OPIS_PRZED, ())
        case StanDzialalnosci.DZIALA:
            return _dozwolona(r, True, _OPIS_DZIALA, ())
        case StanDzialalnosci.ZAWIESZONA:
            return _zawieszona(r, d.czynnosc)
        case StanDzialalnosci.ZAKONCZONA:
            raise ValueError("Zakończona działalność ma osobną regułę dla CEIDG i KRS, to błąd programu.")
        case _:
            assert_never(d.stan)


def _zawieszona(r: Rachunek, czynnosc: CzynnoscFirmy) -> Obliczenie:
    if czynnosc is CzynnoscFirmy.BIEZACA_SPRZEDAZ:
        return _dozwolona(r, False, _OPIS_ZAWIESZONA_ZAKAZ, (PP_25_1,))
    return _dozwolona(r, True, _OPIS_ZAWIESZONA_WOLNO, (_podstawa_zawieszenia(czynnosc),))


def _podstawa_zawieszenia(czynnosc: CzynnoscFirmy) -> Podstawa:
    match czynnosc:
        case CzynnoscFirmy.ZABEZPIECZENIE_ZRODLA:
            return PP_25_2_1
        case CzynnoscFirmy.NALEZNOSC_SPRZED | CzynnoscFirmy.ZOBOWIAZANIE_SPRZED:
            return PP_25_2_2
        case CzynnoscFirmy.ZBYCIE_SRODKA:
            return PP_25_2_3
        case CzynnoscFirmy.PRZYCHOD_FINANSOWY:
            return PP_25_2_6
        case CzynnoscFirmy.OBOWIAZEK_USTAWOWY:
            return PP_25_2_5
        case CzynnoscFirmy.BIEZACA_SPRZEDAZ:
            raise ValueError("Bieżąca sprzedaż nie ma punktu w art. 25 ust. 2, to błąd programu.")
        case _:
            assert_never(czynnosc)


def _po_koncu_ceidg(r: Rachunek, czynnosc: CzynnoscFirmy) -> Obliczenie:
    if czynnosc is CzynnoscFirmy.BIEZACA_SPRZEDAZ:
        return _dozwolona(r, False, _OPIS_CEIDG_ZAKAZ, (PP_26,))
    return _dozwolona(r, True, _OPIS_CEIDG_WOLNO, (PP_26,))


def _dozwolona(r: Rachunek, wartosc: bool, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("dozwolona", "Czynność wolno wykonać", wartosc, opis, przepisy)
    return r.wynik()


CZYNNOSC_W_ZAWIESZENIU = Wybor(
    klucz="rdzen.czynnosc_w_zawieszeniu",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=czynnosc_ceidg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=czynnosc_krs, okno=Okno(OD, None)),
    ),
)

WYBORY: tuple[Wybor[DaneCzynnosci], ...] = (CZYNNOSC_W_ZAWIESZENIU,)
