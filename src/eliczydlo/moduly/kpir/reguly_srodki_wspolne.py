"""Wiersze wyborów odpisów i kosztów środków trwałych według formy firmy i księgi.

Odpisy podatnika PIT liczy się w każdej księdze. Spółka z o.o. liczy je według ustawy o CIT, a przy ryczałcie
odpisy nie są kosztem, więc składnik tylko wpisuje się do wykazu.
"""

from __future__ import annotations

from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Stan, Wiersz

_JDG_I_SPOLKA_CYWILNA = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA))
_KOSZTY_KPIR_I_KSIEGI = Gdy(
    forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE),
)
_RYCZALT = Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,))
_SPOLKA_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

KODY_ODMOW: tuple[str, ...] = ("kpir.spolka_cit", "kpir.spolka_ma_cit", "kpir.ryczalt_bez_kosztow")


def brak_spolka_cit(okno: Okno) -> Brak:
    return Brak(
        gdy=_SPOLKA_ZOO,
        stan=Stan.NIE_DOTYCZY,
        kod="kpir.spolka_cit",
        komunikat="Spółka z o.o. liczy amortyzację według ustawy o CIT.",
        co_dalej="Użyj operacji amortyzacji spółki.",
        okno=okno,
    )


def brak_ryczalt_bez_kosztow(okno: Okno) -> Brak:
    return Brak(
        gdy=_RYCZALT,
        stan=Stan.NIE_DOTYCZY,
        kod="kpir.ryczalt_bez_kosztow",
        komunikat="Przy ryczałcie odpisów i wydatków nie zalicza się do kosztów.",
        co_dalej="Składnik nadal wpisz do wykazu środków trwałych.",
        okno=okno,
    )


def brak_spolka_ma_cit(okno: Okno) -> Brak:
    return Brak(
        gdy=_SPOLKA_ZOO,
        stan=Stan.NIE_DOTYCZY,
        kod="kpir.spolka_ma_cit",
        komunikat="Spółka z o.o. liczy to według ustawy o CIT.",
        co_dalej="Użyj operacji w module ksiąg i CIT.",
        okno=okno,
    )


def odpisy_pit[D](regula: Regula[D], okno: Okno) -> tuple[Wiersz[D] | Brak, ...]:
    """Wiersze wyboru dla reguł wysokości odpisu i stawki."""
    return (Wiersz(gdy=_JDG_I_SPOLKA_CYWILNA, regula=regula, okno=okno), brak_spolka_cit(okno))


def koszty_pit[D](regula: Regula[D], okno: Okno) -> tuple[Wiersz[D] | Brak, ...]:
    """Wiersze wyboru dla reguł kosztu i przychodu. Ryczałt i spółka z o.o. dostają odmowę z powodem."""
    return (
        Wiersz(gdy=_KOSZTY_KPIR_I_KSIEGI, regula=regula, okno=okno),
        brak_ryczalt_bez_kosztow(okno),
        brak_spolka_ma_cit(okno),
    )
