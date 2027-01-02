"""Reguły zgłoszenia płatnika do ZUS: dokument i droga zależą od formy, płatnika i dnia zdarzenia."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus.dane_terminy import DrogaZgloszenia, Platnik
from eliczydlo.moduly.zus.dane_zgloszenia import DaneZgloszeniaPlatnika
from eliczydlo.moduly.zus.podstawy import SUS_43_1, SUS_43_5A, SUS_43_5AA, SUS_43_5B, SUS_43_5C, SUS_44_2
from eliczydlo.moduly.zus.reguly_terminy import OD
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Spółka cywilna zgłasza się w ZUS do końca października 2028 r. Od 1.11.2028 r. zgłasza się przez CEIDG (SUS art. 43 ust. 5aa).
_KONIEC_ZPA = date(2028, 10, 31)
_START_CEIDG = date(2028, 11, 1)


def _zgloszenie(
    r: Rachunek, d: DaneZgloszeniaPlatnika, dokument: str, droga: DrogaZgloszenia, przepisy: tuple[Podstawa, ...]
) -> Obliczenie:
    r.ustal("zdarzenie", "Zdarzenie płatnika", d.zdarzenie.name, "Zdarzenie wskazane przy zgłoszeniu.", ())
    r.ustal("dokument", "Dokument zgłoszenia", dokument, "Dokument wynika z formy i płatnika.", przepisy)
    r.ustal("droga", "Droga zgłoszenia", droga.name, "Droga wynika z formy i płatnika.", przepisy)
    r.termin("zus.termin_zgloszenia", d.dzien)
    return r.wynik()


def _jdg(r: Rachunek, d: DaneZgloszeniaPlatnika) -> Obliczenie:
    # Przedsiębiorca zgłasza się przez wpis do CEIDG albo w ZUS, a płatnik składek to on sam.
    return _zgloszenie(r, d, "wpis do CEIDG", DrogaZgloszenia.CEIDG_ALBO_ZUS, (SUS_43_5A,))


def _spolka_cywilna(r: Rachunek, d: DaneZgloszeniaPlatnika) -> Obliczenie:
    match d.platnik:
        case Platnik.FIRMA:
            return _zgloszenie(r, d, "ZPA", DrogaZgloszenia.ZUS, (SUS_43_1, SUS_43_5A))
        case Platnik.WLASCICIEL:
            return _zgloszenie(r, d, "wpis do CEIDG", DrogaZgloszenia.CEIDG_ALBO_ZUS, (SUS_43_5A,))
        case _:
            assert_never(d.platnik)


def _spolka_zoo(r: Rachunek, d: DaneZgloszeniaPlatnika) -> Obliczenie:
    # Spółka z KRS zgłasza tylko dane uzupełniające do urzędu skarbowego, bez ZPA (art. 43 ust. 5c).
    match d.platnik:
        case Platnik.FIRMA:
            return _zgloszenie(
                r, d, "dane uzupełniające, bez ZPA", DrogaZgloszenia.URZAD_SKARBOWY, (SUS_43_5B, SUS_43_5C, SUS_44_2)
            )
        case Platnik.WLASCICIEL:
            return _zgloszenie(r, d, "ZFA", DrogaZgloszenia.ZUS, (SUS_43_5B, SUS_44_2))
        case _:
            assert_never(d.platnik)


WYBOR_ZGLOSZENIA_PLATNIKA: Wybor[DaneZgloszeniaPlatnika] = Wybor(
    klucz="zus.zgloszenie_platnika",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=_jdg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=_spolka_cywilna, okno=Okno(OD, _KONIEC_ZPA)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.spolka_cywilna_przez_ceidg",
            komunikat="Od 1.11.2028 spółkę cywilną zgłasza się na podstawie ustawy o CEIDG.",
            co_dalej="Zgłoś spółkę albo zmianę w CEIDG.",
            okno=Okno(_START_CEIDG, None),
            przepisy=(SUS_43_5AA,),
        ),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=_spolka_zoo, okno=Okno(OD, None)),
    ),
)
