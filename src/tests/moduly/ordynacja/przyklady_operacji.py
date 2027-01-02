"""Przykłady operacji modułu ordynacji dla wspólnego testu wejść: składa części tematyczne w jedną listę.

Części leżą obok w plikach `przyklady_operacji_<temat>.py`, każda mieści się w limicie długości pliku.
"""

from __future__ import annotations

from tests.moduly.ordynacja.przyklady_operacji_interpretacje import PRZYKLADY as PRZYKLADY_INTERPRETACJI
from tests.moduly.ordynacja.przyklady_operacji_odsetki import PRZYKLADY as PRZYKLADY_ODSETEK
from tests.moduly.ordynacja.przyklady_operacji_pelnomocnictwa import PRZYKLADY as PRZYKLADY_PELNOMOCNICTW
from tests.moduly.ordynacja.przyklady_operacji_pisma import PRZYKLADY as PRZYKLADY_PISM
from tests.moduly.ordynacja.przyklady_operacji_postepowania import PRZYKLADY as PRZYKLADY_POSTEPOWAN
from tests.moduly.ordynacja.przyklady_operacji_terminy import PRZYKLADY as PRZYKLADY_TERMINOW
from tests.moduly.ordynacja.przyklady_operacji_wplaty import PRZYKLADY as PRZYKLADY_WPLAT
from tests.operacje.przyklad import PrzykladOperacji

PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PRZYKLADY_POSTEPOWAN
    + PRZYKLADY_PISM
    + PRZYKLADY_ODSETEK
    + PRZYKLADY_TERMINOW
    + PRZYKLADY_WPLAT
    + PRZYKLADY_INTERPRETACJI
    + PRZYKLADY_PELNOMOCNICTW
)
