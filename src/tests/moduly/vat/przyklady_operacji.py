"""Przykłady operacji modułu vat dla wspólnego testu wejść.

Zebrane z plików tematycznych `przyklady_operacji_<temat>.py`. Operacje bez przykładu podaje kontrola kroku.
"""

from __future__ import annotations

from tests.moduly.vat.przyklady_operacji_kurs_pojazd import PRZYKLADY_KURS_POJAZD
from tests.moduly.vat.przyklady_operacji_limit import PRZYKLADY_LIMIT
from tests.moduly.vat.przyklady_operacji_ocena import PRZYKLADY_OCENA
from tests.moduly.vat.przyklady_operacji_odczyt import PRZYKLADY_ODCZYT
from tests.moduly.vat.przyklady_operacji_pojazd import PRZYKLADY_POJAZD
from tests.moduly.vat.przyklady_operacji_proporcja import PRZYKLADY_PROPORCJA
from tests.moduly.vat.przyklady_operacji_przekazanie import PRZYKLADY_PRZEKAZANIE
from tests.moduly.vat.przyklady_operacji_przelew import PRZYKLADY_PRZELEW
from tests.moduly.vat.przyklady_operacji_rejestracja import PRZYKLADY_REJESTRACJA
from tests.moduly.vat.przyklady_operacji_stan_ue import PRZYKLADY_STAN_UE
from tests.moduly.vat.przyklady_operacji_wpis import PRZYKLADY_WPIS
from tests.moduly.vat.przyklady_operacji_zwolnienie import PRZYKLADY_ZWOLNIENIE
from tests.operacje.przyklad import PrzykladOperacji

PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    *PRZYKLADY_ZWOLNIENIE,
    *PRZYKLADY_WPIS,
    *PRZYKLADY_PRZELEW,
    *PRZYKLADY_REJESTRACJA,
    *PRZYKLADY_LIMIT,
    *PRZYKLADY_POJAZD,
    *PRZYKLADY_PROPORCJA,
    *PRZYKLADY_PRZEKAZANIE,
    *PRZYKLADY_ODCZYT,
    *PRZYKLADY_STAN_UE,
    *PRZYKLADY_KURS_POJAZD,
    *PRZYKLADY_OCENA,
)
