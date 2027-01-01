"""Jawny spis modułów: z ich wyborów i kodów odmów składa się program. Bez skanowania katalogów."""

from __future__ import annotations

from types import ModuleType
from typing import Never

from eliczydlo.moduly import ordynacja
from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.pcc import reguly as pcc_reguly
from eliczydlo.moduly.pcc import usluga as pcc_usluga
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import przepisy as rdzen_przepisy
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.kontekst import ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.wybor import Brak, Wybor

# Moduł dopisuje tu swoje `WYBORY`, `KODY_ODMOW` i źródła, gdy wchodzi do programu.
WYBORY_MODULOW: tuple[tuple[Wybor[Never], ...], ...] = (pcc_reguly.WYBORY,)
KODY_MODULOW: tuple[tuple[str, ...], ...] = (
    pcc_reguly.KODY_ODMOW,
    pcc_usluga.KODY_ODMOW,
    rdzen_usluga.KODY_ODMOW,
    rdzen_usluga_zapisy.KODY_ODMOW,
    rdzen_przepisy.KODY_ODMOW,
)
ZRODLA_ZOBOWIAZAN_MODULOW: tuple[tuple[ZrodloZobowiazan, ...], ...] = (
    (ZrodloZobowiazan("pcc", pcc_usluga.zobowiazania),),
)
ZRODLA_TERMINOW_MODULOW: tuple[tuple[ZrodloTerminow, ...], ...] = ()
ZRODLA_SPRAW_MODULOW: tuple[tuple[ZrodloSpraw, ...], ...] = ()
# Moduł z operacjami wchodzi do rejestru tylko przez ten spis.
MODULY_OPERACJI: tuple[ModuleType, ...] = (rdzen_operacje, przeniesienie_operacje, pcc_operacje)
# Ordynacja ma dziś tylko podstawy, bez reguł i usług. Jest w spisie, żeby każdy katalog `moduly/` był tu zapisany.
MODULY_BEZ_WYBOROW: tuple[ModuleType, ...] = (ordynacja,)


def wybory() -> tuple[Wybor[Never], ...]:
    return tuple(wybor for grupa in WYBORY_MODULOW for wybor in grupa)


def kody_odmow() -> tuple[str, ...]:
    kody = [kod for grupa in KODY_MODULOW for kod in grupa]
    kody.extend(wiersz.kod for wybor in wybory() for wiersz in wybor.wiersze if isinstance(wiersz, Brak))
    # Ten sam kod może być w module i w `Brak`, a lista kodów nie ma duplikatów.
    return tuple(dict.fromkeys(kody))


# Źródła idą w kolejności spisu, a moduł może mieć ich kilka.
def zrodla_zobowiazan() -> tuple[ZrodloZobowiazan, ...]:
    return tuple(zrodlo for grupa in ZRODLA_ZOBOWIAZAN_MODULOW for zrodlo in grupa)


def zrodla_terminow() -> tuple[ZrodloTerminow, ...]:
    return tuple(zrodlo for grupa in ZRODLA_TERMINOW_MODULOW for zrodlo in grupa)


def zrodla_spraw() -> tuple[ZrodloSpraw, ...]:
    return tuple(zrodlo for grupa in ZRODLA_SPRAW_MODULOW for zrodlo in grupa)
