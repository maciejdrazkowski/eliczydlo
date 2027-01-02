"""Jawny spis modułów: z ich wyborów i kodów odmów składa się program. Bez skanowania katalogów."""

from __future__ import annotations

from types import ModuleType
from typing import Never

from eliczydlo.moduly import bank, doradca
from eliczydlo.moduly.ordynacja import operacje as ordynacja_operacje
from eliczydlo.moduly.ordynacja import reguly as ordynacja_reguly
from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja import usluga_decyzja as ordynacja_decyzja
from eliczydlo.moduly.ordynacja import usluga_mdr as ordynacja_usluga_mdr
from eliczydlo.moduly.ordynacja import usluga_e_us as ordynacja_usluga_e_us
from eliczydlo.moduly.ordynacja import usluga_kontrola_kas as ordynacja_usluga_kontrola_kas
from eliczydlo.moduly.bank import operacje as bank_operacje
from eliczydlo.moduly.bank import reguly as bank_reguly
from eliczydlo.moduly.bank import usluga as bank_usluga
from eliczydlo.moduly.cit import operacje as cit_operacje
from eliczydlo.moduly.cit import reguly as cit_reguly
from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import operacje as doradca_operacje
from eliczydlo.moduly.doradca import reguly as doradca_reguly
from eliczydlo.moduly.doradca import usluga as doradca_usluga
from eliczydlo.moduly.faktury import operacje_komunikaty as faktury_operacje_komunikaty
from eliczydlo.moduly.faktury import operacje_oss as faktury_operacje_oss
from eliczydlo.moduly.faktury import usluga_odczyt as faktury_usluga_odczyt
from eliczydlo.moduly.faktury import usluga_oss as faktury_usluga_oss
from eliczydlo.moduly.faktury import operacje_skutki as faktury_operacje_skutki
from eliczydlo.moduly.faktury import reguly as faktury_reguly
from eliczydlo.moduly.faktury import usluga_komunikaty as faktury_usluga_komunikaty
from eliczydlo.moduly.ksiegi import operacje as ksiegi_operacje
from eliczydlo.moduly.ksiegi import reguly as ksiegi_reguly
from eliczydlo.moduly.kpir import operacje as kpir_operacje
from eliczydlo.moduly.kpir import reguly as kpir_reguly
from eliczydlo.moduly.kpir import usluga_ksiega as kpir_usluga_ksiega
from eliczydlo.moduly.kpir import usluga_pojazd as kpir_usluga_pojazd
from eliczydlo.moduly.kpir import usluga_obowiazek as kpir_usluga_obowiazek
from eliczydlo.moduly.kpir import usluga_reczny as kpir_usluga_reczny
from eliczydlo.moduly.kpir import usluga_wpis as kpir_usluga_wpis
from eliczydlo.moduly.kpir import usluga_spis as kpir_usluga_spis
from eliczydlo.moduly.kpir import usluga_dochod as kpir_usluga_dochod
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.ryczalt import operacje as ryczalt_operacje
from eliczydlo.moduly.ryczalt import usluga_odliczenia as ryczalt_usluga_odliczenia
from eliczydlo.moduly.ryczalt import usluga_nowi as ryczalt_usluga_nowi
from eliczydlo.moduly.ryczalt import usluga_sankcja as ryczalt_usluga_sankcja
from eliczydlo.moduly.ryczalt import usluga_terminy as ryczalt_usluga_terminy
from eliczydlo.moduly.ryczalt import usluga as ryczalt_usluga
from eliczydlo.moduly.ryczalt import reguly as ryczalt_reguly
from eliczydlo.moduly.pcc import reguly as pcc_reguly
from eliczydlo.moduly.pcc import usluga as pcc_usluga
from eliczydlo.moduly.pcc import usluga_zaplata as pcc_usluga_zaplata
from eliczydlo.moduly.zus import operacje as zus_operacje
from eliczydlo.moduly.zus import reguly as zus_reguly
from eliczydlo.moduly.zus import usluga as zus_usluga
from eliczydlo.moduly.pit import operacje as pit_operacje
from eliczydlo.moduly.pit import reguly as pit_reguly
from eliczydlo.moduly.pit import reguly_zagranica as pit_zagranica
from eliczydlo.moduly.pit import reguly_zeznanie_liniowe as pit_zeznanie_liniowe
from eliczydlo.moduly.pit import reguly_zeznanie_podstawa as pit_zeznanie_podstawa
from eliczydlo.moduly.pit import reguly_zeznanie_skala as pit_zeznanie_skala
from eliczydlo.moduly.pit import usluga as pit_usluga
from eliczydlo.moduly.pit import usluga_inwestycje as pit_usluga_inwestycje
from eliczydlo.moduly.pit import usluga_inwestycje_utrata as pit_usluga_inwestycje_utrata
from eliczydlo.moduly.pit import usluga_odliczenia as pit_usluga_odliczenia
from eliczydlo.moduly.pit import usluga_ulgi_firmy as pit_usluga_ulgi_firmy
from eliczydlo.moduly.pit import usluga_ulgi_historia as pit_usluga_ulgi_historia
from eliczydlo.moduly.pit import usluga_ulgi_rozliczenie as pit_usluga_ulgi_rozliczenie
from eliczydlo.moduly.place import operacje as place_operacje
from eliczydlo.moduly.place import reguly as place_reguly
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import operacje_zlozenia as rdzen_operacje_zlozenia
from eliczydlo.moduly.rdzen import usluga_deklaracje_odczyt as rdzen_usluga_deklaracje_odczyt
from eliczydlo.moduly.rdzen import usluga_wysylki as rdzen_usluga_wysylki
from eliczydlo.moduly.rdzen import reguly as rdzen_reguly
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_dokument_szukaj as rdzen_usluga_dokument_szukaj
from eliczydlo.moduly.rdzen import usluga_dokumenty as rdzen_usluga_dokumenty
from eliczydlo.moduly.rdzen import usluga_umowy as rdzen_usluga_umowy
from eliczydlo.moduly.rdzen import usluga_duplikaty as rdzen_usluga_duplikaty
from eliczydlo.moduly.rdzen import usluga_dokument_pozycje as rdzen_usluga_dokument_pozycje
from eliczydlo.moduly.rdzen import usluga_uchwaly as rdzen_usluga_uchwaly
from eliczydlo.moduly.vat import operacje as vat_operacje
from eliczydlo.moduly.vat import reguly as vat_reguly
from eliczydlo.moduly.vat import reguly_odliczenie as vat_reguly_odliczenie
from eliczydlo.moduly.vat import usluga_proporcja as vat_usluga_proporcja
from eliczydlo.moduly.vat import usluga_rejestracja as vat_usluga_rejestracja
from eliczydlo.moduly.vat import usluga_stan_ue as vat_usluga_stan_ue
from eliczydlo.moduly.vat import usluga_limit as vat_usluga_limit
from eliczydlo.moduly.vat import usluga_zwolnienie as vat_usluga_zwolnienie
from eliczydlo.moduly.vat import usluga_oss_kwoty as vat_usluga_oss_kwoty
from eliczydlo.moduly.vat import usluga_procedury as vat_usluga_procedury
from eliczydlo.moduly.vat import usluga_sme as vat_usluga_sme
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.kontekst import ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.wybor import Brak, Wybor

# Moduł dopisuje tu swoje `WYBORY`, `KODY_ODMOW` i źródła, gdy wchodzi do programu.
WYBORY_MODULOW: tuple[tuple[Wybor[Never], ...], ...] = (
    kpir_reguly.WYBORY,
    pcc_reguly.WYBORY,
    zus_reguly.WYBORY,
    faktury_reguly.WYBORY,
    ksiegi_reguly.WYBORY,
    pit_reguly.WYBORY,
    pit_zagranica.WYBORY,
    pit_zeznanie_liniowe.WYBORY,
    pit_zeznanie_podstawa.WYBORY,
    pit_zeznanie_skala.WYBORY,
    ryczalt_reguly.WYBORY,
    vat_reguly.WYBORY,
    ordynacja_reguly.WYBORY,
    rdzen_reguly.WYBORY,
    cit_reguly.WYBORY,
    bank_reguly.WYBORY,
    doradca_reguly.WYBORY,
    place_reguly.WYBORY,
)
KODY_MODULOW: tuple[tuple[str, ...], ...] = (
    pcc_reguly.KODY_ODMOW,
    zus_usluga.KODY_ODMOW,
    faktury_reguly.KODY_ODMOW,
    faktury_usluga_komunikaty.KODY_ODMOW,
    faktury_usluga_odczyt.KODY_ODMOW,
    faktury_usluga_oss.KODY_ODMOW,
    pit_reguly.KODY_ODMOW,
    pit_zagranica.KODY_ODMOW,
    pit_zeznanie_liniowe.KODY_ODMOW,
    pit_zeznanie_podstawa.KODY_ODMOW,
    pit_zeznanie_skala.KODY_ODMOW,
    pit_usluga_inwestycje.KODY_ODMOW,
    pit_usluga_inwestycje_utrata.KODY_ODMOW,
    pit_usluga_odliczenia.KODY_ODMOW,
    pit_usluga_ulgi_firmy.KODY_ODMOW,
    pit_usluga_ulgi_historia.KODY_ODMOW,
    pit_usluga_ulgi_rozliczenie.KODY_ODMOW,
    place_reguly.KODY_ODMOW,
    ryczalt_reguly.KODY_ODMOW,
    ryczalt_usluga_odliczenia.KODY_ODMOW,
    ryczalt_usluga_sankcja.KODY_ODMOW,
    ryczalt_usluga_nowi.KODY_ODMOW,
    vat_reguly.KODY_ODMOW,
    vat_reguly_odliczenie.KODY_ODMOW,
    vat_usluga_zwolnienie.KODY_ODMOW,
    vat_usluga_limit.KODY_ODMOW,
    vat_usluga_stan_ue.KODY_ODMOW,
    vat_usluga_rejestracja.KODY_ODMOW,
    vat_usluga_sme.KODY_ODMOW,
    vat_usluga_procedury.KODY_ODMOW,
    vat_usluga_oss_kwoty.KODY_ODMOW,
    vat_usluga_proporcja.KODY_ODMOW,
    ksiegi_reguly.KODY_ODMOW,
    ksiegi_usluga.KODY_ODMOW,
    ordynacja_reguly.KODY_ODMOW,
    ordynacja_usluga.KODY_ODMOW,
    ordynacja_usluga_kontrola_kas.KODY_ODMOW,
    ordynacja_usluga_e_us.KODY_ODMOW,
    kpir_reguly.KODY_ODMOW,
    kpir_usluga_ksiega.KODY_ODMOW,
    kpir_usluga_obowiazek.KODY_ODMOW,
    kpir_usluga_wpis.KODY_ODMOW,
    kpir_usluga_reczny.KODY_ODMOW,
    kpir_usluga_pojazd.KODY_ODMOW,
    kpir_usluga_spis.KODY_ODMOW,
    kpir_usluga_dochod.KODY_ODMOW,
    pcc_usluga.KODY_ODMOW,
    pcc_usluga_zaplata.KODY_ODMOW,
    rdzen_usluga.KODY_ODMOW,
    rdzen_usluga_dokumenty.KODY_ODMOW,
    rdzen_usluga_dokument_szukaj.KODY_ODMOW,
    rdzen_usluga_umowy.KODY_ODMOW,
    rdzen_usluga_duplikaty.KODY_ODMOW,
    rdzen_usluga_dokument_pozycje.KODY_ODMOW,
    rdzen_usluga_uchwaly.KODY_ODMOW,
    rdzen_operacje_zlozenia.KODY_ODMOW,
    rdzen_usluga_wysylki.KODY_ODMOW,
    rdzen_usluga_deklaracje_odczyt.KODY_ODMOW,
    rdzen_reguly.KODY_ODMOW,
    cit_reguly.KODY_ODMOW,
    cit_usluga.KODY_ODMOW,
    bank_reguly.KODY_ODMOW,
    bank_usluga.KODY_ODMOW,
    doradca_usluga.KODY_ODMOW,
    ryczalt_usluga.KODY_ODMOW,
)
ZRODLA_ZOBOWIAZAN_MODULOW: tuple[tuple[ZrodloZobowiazan, ...], ...] = (
    (ZrodloZobowiazan("kpir", kpir_usluga_obowiazek.zobowiazania),),
    (ZrodloZobowiazan("pcc", pcc_usluga.zobowiazania),),
    (ZrodloZobowiazan("ordynacja", ordynacja_usluga.zobowiazania),),
    (ZrodloZobowiazan("ordynacja", ordynacja_decyzja.zobowiazania_rat),),
    (ZrodloZobowiazan("ordynacja", ordynacja_usluga.zobowiazania_pism),),
    (ZrodloZobowiazan("ordynacja", ordynacja_usluga_mdr.zobowiazania_mdr),),
    (ZrodloZobowiazan("rdzen", rdzen_usluga.zobowiazania),),
    (ZrodloZobowiazan("vat", vat_usluga_rejestracja.zobowiazania_vat_r),),
    (ZrodloZobowiazan("vat", vat_usluga_sme.zobowiazania_sme),),
    (ZrodloZobowiazan("vat", vat_usluga_procedury.zobowiazania_oss),),
    (ZrodloZobowiazan("cit", cit_usluga.zobowiazania),),
    (ZrodloZobowiazan("zus", zus_usluga.zobowiazania),),
    (ZrodloZobowiazan("pit", pit_usluga.zobowiazania_inwestycji),),
    (ZrodloZobowiazan("pit", pit_usluga.zobowiazania_ulg),),
    (ZrodloZobowiazan("ryczalt", ryczalt_usluga_terminy.zobowiazania),),
)
ZRODLA_TERMINOW_MODULOW: tuple[tuple[ZrodloTerminow, ...], ...] = (
    (ZrodloTerminow("pcc", pcc_usluga_zaplata.termin_platnosci),),
    (ZrodloTerminow("cit", cit_usluga.termin_platnosci),),
    (ZrodloTerminow("pit", pit_usluga.termin_platnosci),),
)
ZRODLA_SPRAW_MODULOW: tuple[tuple[ZrodloSpraw, ...], ...] = (
    (ZrodloSpraw("rdzen", rdzen_usluga_wysylki.sprawy_wysylek),),
    (ZrodloSpraw("rdzen.umowy", rdzen_usluga_umowy.sprawy_umow),),
)
# Moduł z operacjami wchodzi do rejestru tylko przez ten spis.
MODULY_OPERACJI: tuple[ModuleType, ...] = (
    rdzen_operacje,
    przeniesienie_operacje,
    kpir_operacje,
    pcc_operacje,
    zus_operacje,
    faktury_operacje_komunikaty,
    faktury_operacje_oss,
    faktury_operacje_skutki,
    vat_operacje,
    ordynacja_operacje,
    pit_operacje,
    ksiegi_operacje,
    ryczalt_operacje,
    cit_operacje,
    bank_operacje,
    doradca_operacje,
    place_operacje,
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
