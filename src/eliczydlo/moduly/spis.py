"""Jawny spis modułów: z ich wyborów i kodów odmów składa się program. Bez skanowania katalogów."""

from __future__ import annotations

from types import ModuleType
from typing import Never

from eliczydlo.moduly import bank, doradca
from eliczydlo.moduly.ordynacja import operacje as ordynacja_operacje
from eliczydlo.moduly.ordynacja import reguly as ordynacja_reguly
from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja import reguly_zaliczenie as ordynacja_reguly_zaliczenie
from eliczydlo.moduly.ordynacja import usluga_terminy as ordynacja_usluga_terminy
from eliczydlo.moduly.ordynacja import usluga_zaliczenie as ordynacja_usluga_zaliczenie
from eliczydlo.moduly.bank import operacje as bank_operacje
from eliczydlo.moduly.bank import reguly as bank_reguly
from eliczydlo.moduly.bank import usluga as bank_usluga
from eliczydlo.moduly.cit import operacje as cit_operacje
from eliczydlo.moduly.cit import reguly as cit_reguly
from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import operacje as doradca_operacje
from eliczydlo.moduly.doradca import reguly as doradca_reguly
from eliczydlo.moduly.doradca import usluga as doradca_usluga
from eliczydlo.moduly.faktury import reguly as faktury_reguly
from eliczydlo.moduly.ksiegi import operacje as ksiegi_operacje
from eliczydlo.moduly.ksiegi import reguly as ksiegi_reguly
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.ryczalt import operacje as ryczalt_operacje
from eliczydlo.moduly.ryczalt import usluga_odliczenia as ryczalt_usluga_odliczenia
from eliczydlo.moduly.ryczalt import usluga as ryczalt_usluga
from eliczydlo.moduly.ryczalt import reguly as ryczalt_reguly
from eliczydlo.moduly.pcc import reguly as pcc_reguly
from eliczydlo.moduly.pcc import usluga as pcc_usluga
from eliczydlo.moduly.pit import operacje as pit_operacje
from eliczydlo.moduly.pit import reguly as pit_reguly
from eliczydlo.moduly.pit import reguly_zagranica as pit_zagranica
from eliczydlo.moduly.place import reguly as place_reguly
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import operacje_zlozenia as rdzen_operacje_zlozenia
from eliczydlo.moduly.rdzen import przepisy as rdzen_przepisy
from eliczydlo.moduly.rdzen import reguly as rdzen_reguly
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_kody as rdzen_usluga_kody
from eliczydlo.moduly.rdzen import usluga_kontrahent as rdzen_usluga_kontrahent
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_usluga_osoby
from eliczydlo.moduly.rdzen import usluga_qr as rdzen_usluga_qr
from eliczydlo.moduly.rdzen import usluga_wersja as rdzen_usluga_wersja
from eliczydlo.moduly.rdzen import usluga_wycena as rdzen_usluga_wycena
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_usluga_zlozenia
from eliczydlo.moduly.vat import operacje as vat_operacje
from eliczydlo.moduly.vat import reguly as vat_reguly
from eliczydlo.moduly.vat import reguly_odliczenie as vat_reguly_odliczenie
from eliczydlo.moduly.vat import usluga_zwolnienie as vat_usluga_zwolnienie
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.kontekst import ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.wybor import Brak, Wybor

# Moduł dopisuje tu swoje `WYBORY`, `KODY_ODMOW` i źródła, gdy wchodzi do programu.
WYBORY_MODULOW: tuple[tuple[Wybor[Never], ...], ...] = (
    pcc_reguly.WYBORY,
    faktury_reguly.WYBORY,
    ksiegi_reguly.WYBORY,
    pit_reguly.WYBORY,
    pit_zagranica.WYBORY,
    ryczalt_reguly.WYBORY,
    vat_reguly.WYBORY,
    ordynacja_reguly.WYBORY,
    rdzen_reguly.WYBORY,
    cit_reguly.WYBORY,
    bank_reguly.WYBORY,
    doradca_reguly.WYBORY,
)
KODY_MODULOW: tuple[tuple[str, ...], ...] = (
    pcc_reguly.KODY_ODMOW,
    faktury_reguly.KODY_ODMOW,
    pit_reguly.KODY_ODMOW,
    pit_zagranica.KODY_ODMOW,
    place_reguly.KODY_ODMOW,
    ryczalt_reguly.KODY_ODMOW,
    ryczalt_usluga_odliczenia.KODY_ODMOW,
    vat_reguly.KODY_ODMOW,
    vat_reguly_odliczenie.KODY_ODMOW,
    vat_usluga_zwolnienie.KODY_ODMOW,
    ksiegi_usluga.KODY_ODMOW,
    ordynacja_reguly.KODY_ODMOW,
    ordynacja_usluga.KODY_ODMOW,
    ordynacja_usluga_terminy.KODY_ODMOW,
    ordynacja_reguly_zaliczenie.KODY_ODMOW,
    ordynacja_usluga_zaliczenie.KODY_ODMOW,
    pcc_usluga.KODY_ODMOW,
    rdzen_usluga.KODY_ODMOW,
    rdzen_usluga_kody.KODY_ODMOW,
    rdzen_usluga_kontrahent.KODY_ODMOW,
    rdzen_usluga_zapisy.KODY_ODMOW,
    rdzen_usluga_zlozenia.KODY_ODMOW,
    rdzen_operacje_zlozenia.KODY_ODMOW,
    rdzen_usluga_qr.KODY_ODMOW,
    rdzen_usluga_wersja.KODY_ODMOW,
    rdzen_przepisy.KODY_ODMOW,
    rdzen_reguly.KODY_ODMOW,
    cit_reguly.KODY_ODMOW,
    rdzen_usluga_osoby.KODY_ODMOW,
    rdzen_usluga_wycena.KODY_ODMOW,
    cit_usluga.KODY_ODMOW,
    bank_usluga.KODY_ODMOW,
    doradca_usluga.KODY_ODMOW,
    ryczalt_usluga.KODY_ODMOW,
)
ZRODLA_ZOBOWIAZAN_MODULOW: tuple[tuple[ZrodloZobowiazan, ...], ...] = (
    (ZrodloZobowiazan("pcc", pcc_usluga.zobowiazania),),
    (ZrodloZobowiazan("ordynacja", ordynacja_usluga.zobowiazania),),
    (ZrodloZobowiazan("rdzen", rdzen_usluga.zobowiazania),),
)
ZRODLA_TERMINOW_MODULOW: tuple[tuple[ZrodloTerminow, ...], ...] = ()
ZRODLA_SPRAW_MODULOW: tuple[tuple[ZrodloSpraw, ...], ...] = ()
# Moduł z operacjami wchodzi do rejestru tylko przez ten spis.
MODULY_OPERACJI: tuple[ModuleType, ...] = (
    rdzen_operacje,
    przeniesienie_operacje,
    pcc_operacje,
    vat_operacje,
    ordynacja_operacje,
    pit_operacje,
    ksiegi_operacje,
    ryczalt_operacje,
    cit_operacje,
    bank_operacje,
    doradca_operacje,
)
# Moduły bez wyborów są tu jako katalogi `moduly/`. Moduły z wyborami są wyżej, w `WYBORY_MODULOW` i `KODY_MODULOW`.
MODULY_BEZ_WYBOROW: tuple[ModuleType, ...] = (bank, doradca)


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
