"""Jawny spis modułów: z ich wyborów i kodów odmów składa się program. Bez skanowania katalogów."""

from __future__ import annotations

from types import ModuleType
from typing import Never

from eliczydlo.moduly import ordynacja, ryczalt
from eliczydlo.moduly.ordynacja import operacje as ordynacja_operacje
from eliczydlo.moduly.ordynacja import reguly as ordynacja_reguly
from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja import usluga_sprawozdanie as ordynacja_sprawozdanie
from eliczydlo.moduly.ordynacja import usluga_terminy as ordynacja_usluga_terminy
from eliczydlo.moduly.faktury import reguly as faktury_reguly
from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.pcc import reguly as pcc_reguly
from eliczydlo.moduly.pcc import usluga as pcc_usluga
from eliczydlo.moduly.pit import reguly as pit_reguly
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import przepisy as rdzen_przepisy
from eliczydlo.moduly.rdzen import reguly_likwidacja as rdzen_reguly_likwidacja
from eliczydlo.moduly.rdzen import reguly_regon as rdzen_reguly_regon
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_kody as rdzen_usluga_kody
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_usluga_osoby
from eliczydlo.moduly.rdzen import usluga_qr as rdzen_usluga_qr
from eliczydlo.moduly.rdzen import reguly_wycena as rdzen_reguly_wycena
from eliczydlo.moduly.rdzen import usluga_wersja as rdzen_usluga_wersja
from eliczydlo.moduly.rdzen import usluga_wycena as rdzen_usluga_wycena
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.vat import reguly as vat_reguly
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.kontekst import ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.wybor import Brak, Wybor

# Moduł dopisuje tu swoje `WYBORY`, `KODY_ODMOW` i źródła, gdy wchodzi do programu.
WYBORY_MODULOW: tuple[tuple[Wybor[Never], ...], ...] = (
    pcc_reguly.WYBORY,
    faktury_reguly.WYBORY,
    pit_reguly.WYBORY,
    vat_reguly.WYBORY,
    ordynacja_reguly.WYBORY,
    rdzen_reguly_likwidacja.WYBORY,
    rdzen_reguly_regon.WYBORY,
    rdzen_reguly_wycena.WYBORY,
)
KODY_MODULOW: tuple[tuple[str, ...], ...] = (
    pcc_reguly.KODY_ODMOW,
    faktury_reguly.KODY_ODMOW,
    pit_reguly.KODY_ODMOW,
    vat_reguly.KODY_ODMOW,
    ordynacja_reguly.KODY_ODMOW,
    ordynacja_usluga.KODY_ODMOW,
    ordynacja_usluga_terminy.KODY_ODMOW,
    pcc_usluga.KODY_ODMOW,
    rdzen_usluga.KODY_ODMOW,
    rdzen_usluga_kody.KODY_ODMOW,
    rdzen_usluga_zapisy.KODY_ODMOW,
    rdzen_usluga_qr.KODY_ODMOW,
    rdzen_usluga_wersja.KODY_ODMOW,
    rdzen_przepisy.KODY_ODMOW,
    rdzen_reguly_likwidacja.KODY_ODMOW,
    rdzen_reguly_regon.KODY_ODMOW,
    rdzen_reguly_wycena.KODY_ODMOW,
    rdzen_usluga_osoby.KODY_ODMOW,
    rdzen_usluga_wycena.KODY_ODMOW,
)
ZRODLA_ZOBOWIAZAN_MODULOW: tuple[tuple[ZrodloZobowiazan, ...], ...] = (
    (ZrodloZobowiazan("pcc", pcc_usluga.zobowiazania),),
    (ZrodloZobowiazan("ordynacja", ordynacja_sprawozdanie.zobowiazania_sprawozdania),),
)
ZRODLA_TERMINOW_MODULOW: tuple[tuple[ZrodloTerminow, ...], ...] = ()
ZRODLA_SPRAW_MODULOW: tuple[tuple[ZrodloSpraw, ...], ...] = ()
# Moduł z operacjami wchodzi do rejestru tylko przez ten spis.
MODULY_OPERACJI: tuple[ModuleType, ...] = (rdzen_operacje, przeniesienie_operacje, pcc_operacje, ordynacja_operacje)
# Ordynacja jest tu jako katalog `moduly/`, a jej wybory i kody odmów są wyżej, w `WYBORY_MODULOW` i `KODY_MODULOW`.
# Ryczałt ma dziś tylko dane i podstawy, bez wyborów, więc jest tu jako katalog `moduly/`.
MODULY_BEZ_WYBOROW: tuple[ModuleType, ...] = (ordynacja, ryczalt)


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
