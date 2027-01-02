"""Wiersze wspólne dla wyborów modułu ksiąg: firma bez ksiąg rachunkowych nie wykonuje czynności z ksiąg."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi.podstawy import UOR_2_1_1, UOR_2_1_2, UOR_2_2
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Stan


def brak_ksiag(od: date) -> Brak:
    # KPiR i ewidencja ryczałtu nie są księgami rachunkowymi, więc czynność z ksiąg ich nie dotyczy.
    return Brak(
        gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.EWIDENCJA_RYCZALTU)),
        stan=Stan.NIE_DOTYCZY,
        kod="ksiegi.nie_prowadzi_ksiag",
        komunikat="Firma nie prowadzi ksiąg rachunkowych.",
        co_dalej="Ta czynność dotyczy tylko ksiąg rachunkowych.",
        okno=Okno(od, None),
        przepisy=(UOR_2_1_1, UOR_2_1_2, UOR_2_2),
    )
