"""Usługi modułu vat. Każdy temat ma własny plik `usluga_<temat>.py`, a ten plik tylko je eksportuje."""

from __future__ import annotations

from eliczydlo.moduly.vat.reguly_import import KODY_ODMOW as KODY_ODMOW_IMPORTU
from eliczydlo.moduly.vat.usluga_import import sprawdz_import, wymagaj_importu
from eliczydlo.moduly.vat.usluga_kasowa import (
    KODY_ODMOW as KODY_ODMOW_KASOWA,
    kasowa_obowiazek as kasowa_obowiazek,
    maly_podatnik as maly_podatnik,
    zapisz_sprzedaz_brutto as zapisz_sprzedaz_brutto,
)
from eliczydlo.moduly.vat.usluga_korekta_roczna import KODY_ODMOW as KODY_ODMOW_KOREKTY_ROCZNEJ
from eliczydlo.moduly.vat.usluga_kurs import dzien_kursu, moment_media_najem, zmien_zasade_kursu
from eliczydlo.moduly.vat.usluga_metoda import (
    KODY_ODMOW as KODY_ODMOW_METODY,
    kasowa_sprawdz,
    limit_z_poziomem,
    podglad_ustaw_metode,
    ustaw_metode,
)
from eliczydlo.moduly.vat.usluga_moment import adnotacje, moment
from eliczydlo.moduly.vat.usluga_odliczenie import okres_korekty_zakupu
from eliczydlo.moduly.vat.usluga_okres import byla_czynna as byla_czynna, okres_rozliczenia as okres_rozliczenia
from eliczydlo.moduly.vat.usluga_przelew import (
    ocen_przelew,
    rachunek_banku,
    sprawdz_dzien_wykazu,
    zapisz_rachunek_banku,
)
from eliczydlo.moduly.vat.usluga_pojazd import KODY_ODMOW as KODY_ODMOW_POJAZDU
from eliczydlo.moduly.vat.usluga_przeliczenie import moment_wdt, ostatni_dzien_ebc, przelicz
from eliczydlo.moduly.vat.usluga_rejestracja import (
    KODY_ODMOW as KODY_ODMOW_REJESTRACJI,
    odnotuj_zgloszenie,
    sprawdz_vat_r,
    sprawdz_zmiane_danych,
    zapisz_zdarzenie,
    zdarzenia_vat_r,
    zmien_status_vat,
    zobowiazania_vat_r,
)
from eliczydlo.moduly.vat.usluga_stan_ue import (
    KODY_ODMOW as KODY_ODMOW_STANU_UE,
    stan_informacji_ue,
    termin_informacji_ue,
    wyjasnij_ue,
    zlozone_ue,
)
from eliczydlo.moduly.vat.usluga_zwolnienie import KODY_ODMOW as KODY_ODMOW_ZWOLNIENIA

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ZWOLNIENIA,
    *KODY_ODMOW_IMPORTU,
    *KODY_ODMOW_POJAZDU,
    *KODY_ODMOW_STANU_UE,
    *KODY_ODMOW_REJESTRACJI,
    *KODY_ODMOW_KASOWA,
    *KODY_ODMOW_METODY,
    *KODY_ODMOW_KOREKTY_ROCZNEJ,
)

__all__ = [
    "KODY_ODMOW",
    "adnotacje",
    "byla_czynna",
    "dzien_kursu",
    "kasowa_obowiazek",
    "kasowa_sprawdz",
    "limit_z_poziomem",
    "podglad_ustaw_metode",
    "ustaw_metode",
    "maly_podatnik",
    "moment",
    "moment_media_najem",
    "moment_wdt",
    "ocen_przelew",
    "odnotuj_zgloszenie",
    "okres_korekty_zakupu",
    "okres_rozliczenia",
    "ostatni_dzien_ebc",
    "przelicz",
    "rachunek_banku",
    "sprawdz_dzien_wykazu",
    "sprawdz_import",
    "sprawdz_vat_r",
    "sprawdz_zmiane_danych",
    "zapisz_sprzedaz_brutto",
    "zapisz_zdarzenie",
    "zdarzenia_vat_r",
    "zmien_status_vat",
    "zobowiazania_vat_r",
    "stan_informacji_ue",
    "termin_informacji_ue",
    "wymagaj_importu",
    "wyjasnij_ue",
    "zlozone_ue",
    "zapisz_rachunek_banku",
    "zmien_zasade_kursu",
]
