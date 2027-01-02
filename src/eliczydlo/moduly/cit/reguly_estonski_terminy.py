"""Reguła `cit.estonski_termin`: terminy ryczałtu od dochodów spółek z danych i przyspieszony termin rozdysponowania."""

from __future__ import annotations

from typing import assert_never

from eliczydlo.moduly.cit.dane_estonski import DaneTerminu, RodzajTerminu
from eliczydlo.moduly.cit.podstawy import BRAK_FORMA, CIT_28T_3, OD_ROKU_PODATKOWEGO
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)


def _klucz(rodzaj: RodzajTerminu) -> str:
    match rodzaj:
        case RodzajTerminu.ZAWIADOMIENIE:
            return "cit.estonski_termin_zawiadomienia"
        case RodzajTerminu.CIT8E:
            return "cit.estonski_termin_cit8e"
        case RodzajTerminu.PODZIAL:
            return "cit.estonski_termin_podzialu"
        case RodzajTerminu.ROZDYSPONOWANIE:
            return "cit.estonski_termin_rozdysponowania"
        case RodzajTerminu.NIEUJAWNIONE:
            return "cit.estonski_termin_nieujawnionych"
        case RodzajTerminu.JEDNORAZOWY:
            return "cit.estonski_termin_jednorazowy"
        case RodzajTerminu.MIESIECZNY:
            return "cit.estonski_termin_miesieczny"
        case RodzajTerminu.ZMIANA_WARTOSCI:
            return "cit.estonski_termin_zmiany_wartosci"
        case RodzajTerminu.OSWIADCZENIE:
            return "cit.estonski_termin_oswiadczenia"
        case RodzajTerminu.ZMIANA_OSWIADCZENIA:
            return "cit.estonski_termin_zmiany_oswiadczenia"
        case RodzajTerminu.INFORMACJA_O_WSPOLNIKU:
            return "cit.estonski_termin_informacji_o_wspolniku"
        case _:
            assert_never(rodzaj)


def termin_ryczaltu(r: Rachunek, d: DaneTerminu) -> Obliczenie:
    """Termin z tabeli danych. Gdy rozdysponowanie zaszło przed zwykłym terminem, termin przyspieszony."""
    if d.zdarzenie_przyspieszajace is not None and d.rodzaj is not RodzajTerminu.ROZDYSPONOWANIE:
        # Zdarzenie z art. 28t ust. 3 dotyczy tylko rozdysponowania, więc przy innym rodzaju to błąd wywołania.
        raise ValueError(f"Zdarzenie przyspieszające nie dotyczy rodzaju {d.rodzaj.name}.")
    zwykly = r.termin(_klucz(d.rodzaj), d.zdarzenie, jako="termin_zwykly")
    dzien = zwykly.dzien
    podstawy = zwykly.podstawy
    if d.zdarzenie_przyspieszajace is not None and r.porownaj_dni(
        "przed_terminem",
        "Zdarzenie przed terminem zapłaty, czyli przed dniem terminu po przesunięciu",
        d.zdarzenie_przyspieszajace,
        Relacja.MNIEJSZE,
        zwykly.dzien,
        (CIT_28T_3,),
    ):
        # Porównanie idzie z terminem po przesunięciu z dnia wolnego (art. 12 § 5 Ordynacji), bo to jest termin zapłaty.
        # Zdarzenie w dniu terminu go nie skraca: art. 28t ust. 3 mówi o zdarzeniu przed terminem zapłaty.
        # Termin przyspieszony liczy się od dnia zdarzenia, bo przepis każe zapłacić dzień przed nim.
        przyspieszony = r.termin(
            "cit.estonski_termin_przyspieszony", d.zdarzenie_przyspieszajace, jako="termin_przyspieszony"
        )
        dzien = przyspieszony.dzien
        podstawy = przyspieszony.podstawy
    r.ustal("termin", "Termin", dzien, "Dzień po przesunięciu, wybrany według zdarzenia.", podstawy)
    return r.wynik()


WYBOR_ESTONSKI_TERMIN: Wybor[DaneTerminu] = Wybor(
    klucz="cit.estonski_termin",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=termin_ryczaltu, okno=_OKNO),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneTerminu], ...] = (WYBOR_ESTONSKI_TERMIN,)
