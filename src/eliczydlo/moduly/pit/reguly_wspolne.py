"""Odmowy wspólne dla podatku rocznego: formy, które nie liczą podatku od dochodu albo nie mają ustalanego dochodu."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Stan, Wiersz


def brak_ryczalt(od: date) -> Brak:
    # Ryczałt płaci się od przychodu ewidencjonowanego, więc podatku od dochodu tu nie ma.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.przy_ryczalcie",
        komunikat="Przy ryczałcie nie liczy się podatku od dochodu.",
        co_dalej="Otwórz rozliczenie ryczałtu.",
        okno=Okno(od, None),
    )


def brak_spolka(od: date) -> Brak:
    # Spółka cywilna nie jest podatnikiem PIT, a wspólnicy płacą od swojej części dochodu.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.licz_dla_wspolnika",
        komunikat="Spółka cywilna nie płaci podatku dochodowego. Płacą go wspólnicy.",
        co_dalej="Wybierz wspólnika.",
        okno=Okno(od, None),
    )


def brak_nie_osoba(od: date) -> Brak:
    # Spółka z o.o. jest podatnikiem CIT, więc PIT jej nie dotyczy.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.podatnik_nie_osoba",
        komunikat="Spółka z o.o. płaci CIT, a nie PIT.",
        co_dalej="Otwórz rozliczenie CIT.",
        okno=Okno(od, None),
    )


def brak_kosztow_ryczalt(od: date) -> Brak:
    # Przy ewidencji ryczałtu program nie ustala dochodu ani kosztów podatkowych, więc ich nie liczy.
    return Brak(
        gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.ryczalt_bez_kosztow",
        komunikat="Przy ryczałcie nie ustala się dochodu ani kosztów podatkowych.",
        co_dalej="Otwórz ewidencję ryczałtu.",
        okno=Okno(od, None),
    )


def f_liniowy[D](od: date, regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # PIT-36L obejmuje tylko podatek liniowy, a osoba na skali składa PIT-36, więc jej odmowa wskazuje inną formę.
    return (
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), regula, Okno(od, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.zeznanie_inna_forma",
            komunikat="Ta osoba rozlicza się według skali, więc nie składa PIT-36L.",
            co_dalej="Otwórz zeznanie PIT-36.",
            okno=Okno(od, None),
        ),
        brak_ryczalt(od),
        brak_spolka(od),
        brak_nie_osoba(od),
    )


def f_osoba[D](
    od: date, skala: Regula[D], liniowy: Regula[D], ryczalt: Regula[D] | None
) -> tuple[Wiersz[D] | Brak, ...]:
    # Osoba płaci według skali albo liniowo. Ryczałt nie ma podatku od dochodu, chyba że podano jego regułę.
    return (
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), skala, Okno(od, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), liniowy, Okno(od, None)),
        brak_ryczalt(od)
        if ryczalt is None
        else Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), ryczalt, Okno(od, None)),
        brak_spolka(od),
        brak_nie_osoba(od),
    )
