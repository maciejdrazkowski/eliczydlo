"""Usługi modułu ryczałt. Funkcje publiczne są z plików `usluga_<temat>.py`, a kody odmów składa się tutaj."""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.usluga_poprawki import (
    KODY_ODMOW_POPRAWKI,
    podglad_popraw,
    podglad_zmniejsz,
    popraw_przychod,
    popraw_przychod_w_transakcji,
    uzupelnij_nabywce,
    wpisy_dowodu,
    zmniejsz_przychod,
    zmniejsz_przychod_w_transakcji,
)
from eliczydlo.moduly.ryczalt.usluga_doradca import limit_ryczaltu, ryczalt_od_danych
from eliczydlo.moduly.ryczalt.usluga_odczyt import dostepnosc_ewidencji, ewidencja, liczba_wpisow, numery_dowodow
from eliczydlo.moduly.ryczalt.usluga_podatnik import KODY_ODMOW_PODATNIKA, czesci_wpisow, przychody_podatnika
from eliczydlo.moduly.ryczalt.usluga_reguly import (
    KODY_ODMOW_REGUL,
    pokaz_reguly,
    regula_nabywcy,
    usun_regule,
    zapisz_regule,
    zmien_regule,
)
from eliczydlo.moduly.ryczalt.usluga_roznice import KODY_ODMOW_ROZNICY, dodaj_roznice, dodaj_zbycie
from eliczydlo.moduly.ryczalt.usluga_ustalenia import KODY_ODMOW_USTALEN, rozliczenie_najmu, sposob_wplat
from eliczydlo.moduly.ryczalt.usluga_zamkniecie import (
    KODY_ODMOW_ZAMKNIECIA,
    miesiace_otwarte,
    otworz_miesiac,
    otworz_rok,
    podglad_otworz_miesiac,
    podglad_otworz_rok,
    podglad_zamknij_miesiac,
    podglad_zamknij_rok,
    rok_zamkniety,
    zamknij_miesiac,
    zamknij_miesiac_w_transakcji,
    zamknij_rok,
    zamknij_rok_w_transakcji,
)
from eliczydlo.moduly.ryczalt.usluga_zapis import KODY_ODMOW_ZAPISU, dodaj_przychod, dodaj_przychod_w_transakcji
from eliczydlo.moduly.ryczalt.usluga_faktury import (
    KODY_ODMOW_FAKTURY,
    pozycje_z_kodu,
    propozycja_faktury,
    przychod_z_faktury,
    wpisy_faktur,
    wycofaj_fakture_w_transakcji,
    wycofaj_zaplate_w_transakcji,
    zmniejsz_fakture_w_transakcji,
    zostalo_do_wpisania,
)
from eliczydlo.moduly.ryczalt.usluga_terminy import zobowiazania
from eliczydlo.moduly.ryczalt.usluga_zmniejszenia import wpisy_po_zmniejszeniach

__all__ = [
    "KODY_ODMOW",
    "czesci_wpisow",
    "dodaj_przychod",
    "dodaj_przychod_w_transakcji",
    "dodaj_roznice",
    "dodaj_zbycie",
    "dostepnosc_ewidencji",
    "ewidencja",
    "limit_ryczaltu",
    "liczba_wpisow",
    "miesiace_otwarte",
    "numery_dowodow",
    "otworz_miesiac",
    "otworz_rok",
    "podglad_otworz_miesiac",
    "podglad_otworz_rok",
    "podglad_popraw",
    "podglad_zamknij_miesiac",
    "podglad_zamknij_rok",
    "podglad_zmniejsz",
    "pokaz_reguly",
    "pozycje_z_kodu",
    "propozycja_faktury",
    "przychod_z_faktury",
    "popraw_przychod",
    "popraw_przychod_w_transakcji",
    "przychody_podatnika",
    "regula_nabywcy",
    "rok_zamkniety",
    "rozliczenie_najmu",
    "ryczalt_od_danych",
    "sposob_wplat",
    "usun_regule",
    "uzupelnij_nabywce",
    "wpisy_dowodu",
    "wpisy_faktur",
    "wpisy_po_zmniejszeniach",
    "wycofaj_fakture_w_transakcji",
    "wycofaj_zaplate_w_transakcji",
    "zamknij_miesiac",
    "zamknij_miesiac_w_transakcji",
    "zamknij_rok",
    "zamknij_rok_w_transakcji",
    "zapisz_regule",
    "zmien_regule",
    "zmniejsz_przychod",
    "zmniejsz_fakture_w_transakcji",
    "zmniejsz_przychod_w_transakcji",
    "zobowiazania",
    "zostalo_do_wpisania",
]

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ZAPISU,
    *KODY_ODMOW_POPRAWKI,
    *KODY_ODMOW_ROZNICY,
    *KODY_ODMOW_USTALEN,
    *KODY_ODMOW_PODATNIKA,
    *KODY_ODMOW_REGUL,
    *KODY_ODMOW_ZAMKNIECIA,
    *KODY_ODMOW_FAKTURY,
)
