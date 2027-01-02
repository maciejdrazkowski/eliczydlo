"""Reguła przekształcenia JDG w spółkę z o.o.: dzień przekształcenia i prawa, które przechodzą na spółkę."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_przeksztalcenie import DanePrzeksztalcenia
from eliczydlo.moduly.rdzen.podstawy import KSH_551_5
from eliczydlo.moduly.rdzen.podstawy_przeksztalcenie import KSH_584_1, OP_93A_4
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Najstarszy tekst, który program zna, obowiązuje od tej daty. Dla wcześniejszych wpisów reguły nie ma.
OD = date(2026, 4, 21)

KOD_TYLKO_JDG = "rdzen.przeksztalcenie_tylko_jdg"

KODY_ODMOW: tuple[str, ...] = (KOD_TYLKO_JDG,)


def daty_przeksztalcenia(dzien_wpisu: date) -> tuple[date, date]:
    """Ostatni dzień JDG i pierwszy dzień spółki. Liczą się z samego dnia wpisu, więc wynik nie zależy od reguły."""
    return dzien_przed(dzien_wpisu), dzien_wpisu


def przeksztalcenie_jdg(r: Rachunek, d: DanePrzeksztalcenia) -> Obliczenie:
    ostatni, pierwszy = daty_przeksztalcenia(r.dzien)
    r.ustal(
        "mozliwe",
        "Przekształcenie jest możliwe",
        True,
        "Przedsiębiorca będący osobą fizyczną może przekształcić formę działalności w jednoosobową spółkę kapitałową.",
        (KSH_551_5,),
    )
    r.ustal(
        "ostatni_dzien_jdg",
        "Ostatni dzień JDG",
        ostatni,
        "Działalność trwa do dnia przed wpisem spółki do rejestru.",
        (KSH_584_1,),
    )
    r.ustal(
        "pierwszy_dzien_spolki",
        "Pierwszy dzień spółki",
        pierwszy,
        "Spółka przekształcona powstaje z chwilą wpisu do rejestru.",
        (KSH_584_1,),
    )
    r.ustal(
        "prawo_przechodzi",
        "Prawo przechodzi na spółkę",
        d.kontynuacja_dozwolona,
        "Spółka wstępuje w prawa związane z działalnością, z wyjątkiem tych, których nie da się kontynuować na podstawie przepisów o opodatkowaniu spółek kapitałowych.",
        (OP_93A_4,),
    )
    return r.wynik()


PRZEKSZTALCENIE_JDG = Wybor[DanePrzeksztalcenia](
    klucz="rdzen.przeksztalcenie_jdg",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=przeksztalcenie_jdg, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)),
            stan=Stan.NIEOBSLUGIWANE,
            kod=KOD_TYLKO_JDG,
            komunikat="Program zapisuje tylko przekształcenie jednoosobowej działalności.",
            co_dalej="Przekształcenie spółki rozlicz z księgowym.",
            okno=Okno(OD, None),
        ),
    ),
)

WYBORY: tuple[Wybor[DanePrzeksztalcenia], ...] = (PRZEKSZTALCENIE_JDG,)
