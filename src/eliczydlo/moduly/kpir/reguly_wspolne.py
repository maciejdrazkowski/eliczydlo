"""Wiersze wspólne wyborów KPiR: firma na ryczałcie albo na księgach rachunkowych nie prowadzi tej księgi."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.podstawy import PIT_24A_1, PIT_24A_3
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Stan

# JDG ze skalą i liniowym oraz spółka cywilna prowadzą KPiR, w obu statusach VAT.
KPIR = Gdy(ksiega=(Ksiega.KPIR,))


def wylaczenia(od: date) -> tuple[Brak, ...]:
    # Trzy wiersze razem z KPiR pokrywają wszystkie cechy, a każdy zestaw ma jedną księgę, więc nie nakładają się.
    return (
        Brak(
            gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)),
            stan=Stan.NIE_DOTYCZY,
            kod="kpir.firma_na_ryczalcie",
            komunikat="Firma na ryczałcie nie prowadzi podatkowej księgi przychodów i rozchodów.",
            co_dalej="Użyj ewidencji przychodów.",
            okno=Okno(od, None),
            przepisy=(PIT_24A_3,),
        ),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            stan=Stan.NIE_DOTYCZY,
            kod="kpir.firma_na_ksiegach",
            komunikat="Firma prowadzi księgi rachunkowe, a nie podatkową księgę przychodów i rozchodów.",
            co_dalej="Użyj ksiąg rachunkowych.",
            okno=Okno(od, None),
            przepisy=(PIT_24A_1,),
        ),
    )
