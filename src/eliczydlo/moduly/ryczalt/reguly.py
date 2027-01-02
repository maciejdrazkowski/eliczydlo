"""Wybory i kody odmów modułu ryczałtu. Reguły leżą w plikach `reguly_<temat>.py`, a tutaj są składane razem."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import (
    reguly_jpk_ewp,
    reguly_nowi,
    reguly_odliczenia,
    reguly_okres,
    reguly_zagranica,
    reguly_zatory,
    reguly_zwolnienie,
)
from eliczydlo.moduly.ryczalt.reguly_oswiadczenia import TERMIN_OSWIADCZENIA
from eliczydlo.moduly.ryczalt.reguly_prawo import PRAWO_DO_RYCZALTU, UTRATA_RYCZALTU
from eliczydlo.moduly.ryczalt.reguly_przychod import RZETELNOSC, TERMIN_WPISU, ZMNIEJSZENIE_PRZYCHODU
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_UDZIALU, PRZYCHOD_WPISU
from eliczydlo.moduly.ryczalt.reguly_sankcja import SANKCJA
from eliczydlo.moduly.ryczalt.reguly_skladniki import ZBYCIE
from eliczydlo.moduly.ryczalt.reguly_wykaz import WYKAZ
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.moduly.ryczalt.reguly_doradca import LIMIT_NA_NASTEPNY_ROK, OD_DANYCH
from eliczydlo.moduly.ryczalt.reguly_zastepcza import STAWKA_ZASTEPCZA, WOLNY_ZAWOD, ZWOLNIENIE_ART10
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[Wybor[Never], ...] = (
    reguly_odliczenia.ODLICZENIA,
    reguly_okres.PRAWO_DO_KWARTALU,
    reguly_okres.ZA_OKRES,
    reguly_okres.TERMIN_WPLATY,
    STAWKA_PRZYCHODU,
    PRAWO_DO_RYCZALTU,
    UTRATA_RYCZALTU,
    PRZYCHOD_UDZIALU,
    PRZYCHOD_WPISU,
    ZMNIEJSZENIE_PRZYCHODU,
    ZBYCIE,
    WYKAZ,
    TERMIN_OSWIADCZENIA,
    TERMIN_WPISU,
    RZETELNOSC,
    SANKCJA,
    reguly_zatory.ZATORY,
    reguly_zwolnienie.ZWOLNIENIE,
    reguly_jpk_ewp.JPK_EWP,
    reguly_nowi.NOWI,
    reguly_nowi.NOWI_SPLATA,
    reguly_zagranica.ZAGRANICA,
    STAWKA_ZASTEPCZA,
    WOLNY_ZAWOD,
    ZWOLNIENIE_ART10,
    OD_DANYCH,
    LIMIT_NA_NASTEPNY_ROK,
)

# Kody odmów z wierszy `Brak` dochodzą same w spisie, więc tu są tylko odmowy reguł.
KODY_ODMOW: tuple[str, ...] = (
    *reguly_odliczenia.KODY_ODMOW,
    *reguly_okres.KODY_ODMOW,
    *reguly_zatory.KODY_ODMOW,
    *reguly_zagranica.KODY_ODMOW,
    *reguly_nowi.KODY_ODMOW,
    *reguly_jpk_ewp.KODY_ODMOW,
    "ryczalt.brak_pierwszego_przychodu",
    "ryczalt.brak_przychodu_roku",
    "ryczalt.brak_kursu",
    "ryczalt.kurs_z_innego_dnia",
    "ryczalt.kwota_niedodatnia",
    "ryczalt.kwota_ujemna",
    "ryczalt.zmniejszenie_inna_stawka",
    "ryczalt.najem_zly_punkt",
    "ryczalt.limit_malzonkow_nie_dotyczy",
    "ryczalt.pkwiu_wygasla",
    "ryczalt.brak_sumy_punktu4",
    "ryczalt.brak_powiazania",
    "ryczalt.tylko_najem",
    "ryczalt.udzial_poza_zakresem",
    "ryczalt.brak_vat",
    "ryczalt.vat_za_duzy",
    "ryczalt.vat_ujemny",
    "ryczalt.vat_u_zwolnionego",
    "ryczalt.zbycie_niespojne",
    "ryczalt.brak_daty_nabycia",
    "ryczalt.brak_wartosci_poczatkowej",
    "ryczalt.wykaz_brak_danych",
    "ryczalt.brak_odpowiedzi",
    "ryczalt.jedna_stawka",
    "ryczalt.punkt8_poza_ewidencja",
    "ryczalt.zawod_spoza_listy",
    "ryczalt.brak_odpowiedzi_zatrudnienie",
    "ryczalt.zwolnienie_do_limitu",
    "ryczalt.zwolnienie_spoza_art10",
)
