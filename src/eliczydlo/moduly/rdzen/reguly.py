"""Wybory i kody odmów modułu rdzen: składa wybory z plików tematycznych, a ten plik tylko je zbiera."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import reguly_likwidacja, reguly_regon, reguly_reorganizacja, reguly_udzialy_podatek
from eliczydlo.moduly.rdzen import reguly_dzialalnosc, reguly_firma, reguly_odpady, reguly_wycena, reguly_wystapienie
from eliczydlo.moduly.rdzen import reguly_czynnosc
from eliczydlo.moduly.rdzen import reguly_koniec, reguly_niewyplacalnosc, reguly_obowiazki, reguly_uchwaly
from eliczydlo.moduly.rdzen import reguly_kapital, reguly_ksiega_udzialow, reguly_zarzad, reguly_zawiazanie
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[Wybor[Never], ...] = (
    *reguly_likwidacja.WYBORY,
    *reguly_regon.WYBORY,
    *reguly_reorganizacja.WYBORY_REORGANIZACJI,
    reguly_udzialy_podatek.APORT_DOCHOD,
    reguly_udzialy_podatek.APORT_WYROWNANIE,
    reguly_udzialy_podatek.ZBYCIE_PO_PRZEKSZTALCENIU,
    *reguly_wycena.WYBORY,
    *reguly_wystapienie.WYBORY,
    *reguly_odpady.WYBORY,
    *reguly_obowiazki.WYBORY,
    *reguly_niewyplacalnosc.WYBORY,
    *reguly_firma.WYBORY,
    *reguly_dzialalnosc.WYBORY,
    *reguly_czynnosc.WYBORY,
    *reguly_koniec.WYBORY,
    reguly_zawiazanie.W_ZOO,
    reguly_zawiazanie.TERMIN_ZGLOSZENIA,
    reguly_zawiazanie.TERMINY_WPISU,
    reguly_uchwaly.W_UCHWALA,
    reguly_kapital.W_STRUKTURA_KAPITALU,
    reguly_kapital.W_WYPLATA_WSPOLNIKOWI,
    reguly_ksiega_udzialow.W_ZBYCIE,
    reguly_zarzad.W_MANDAT,
    reguly_zarzad.W_DANE_NA_PISMACH,
    reguly_zarzad.W_BADANIE,
)

KODY_ODMOW: tuple[str, ...] = (
    *reguly_likwidacja.KODY_ODMOW,
    *reguly_regon.KODY_ODMOW,
    *reguly_reorganizacja.KODY_ODMOW_REORGANIZACJI,
    *reguly_udzialy_podatek.KODY_ODMOW,
    *reguly_odpady.KODY_ODMOW,
    *reguly_obowiazki.KODY_ODMOW,
    *reguly_niewyplacalnosc.KODY_ODMOW,
    *reguly_firma.KODY_ODMOW,
    *reguly_dzialalnosc.KODY_ODMOW,
    *reguly_czynnosc.KODY_ODMOW,
    *reguly_koniec.KODY_ODMOW,
    *reguly_wycena.KODY_ODMOW,
    *reguly_zawiazanie.KODY_ODMOW,
    *reguly_uchwaly.KODY_ODMOW,
    *reguly_kapital.KODY_ODMOW,
    *reguly_ksiega_udzialow.KODY_ODMOW,
    *reguly_zarzad.KODY_ODMOW,
)
