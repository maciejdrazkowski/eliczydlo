"""Usługi modułu vat. Każdy temat ma własny plik `usluga_<temat>.py`, a ten plik tylko je eksportuje."""

from __future__ import annotations

from eliczydlo.moduly.vat.reguly_import import KODY_ODMOW as KODY_ODMOW_IMPORTU
from eliczydlo.moduly.vat.usluga_import import sprawdz_import, wymagaj_importu
from eliczydlo.moduly.vat.usluga_kurs import dzien_kursu, moment_media_najem, zmien_zasade_kursu
from eliczydlo.moduly.vat.usluga_moment import adnotacje, moment
from eliczydlo.moduly.vat.usluga_odliczenie import okres_korekty_zakupu
from eliczydlo.moduly.vat.usluga_przelew import (
    ocen_przelew,
    rachunek_banku,
    sprawdz_dzien_wykazu,
    zapisz_rachunek_banku,
)
from eliczydlo.moduly.vat.usluga_pojazd import KODY_ODMOW as KODY_ODMOW_POJAZDU
from eliczydlo.moduly.vat.usluga_przeliczenie import moment_wdt, ostatni_dzien_ebc, przelicz
from eliczydlo.moduly.vat.usluga_zwolnienie import KODY_ODMOW as KODY_ODMOW_ZWOLNIENIA

KODY_ODMOW: tuple[str, ...] = (*KODY_ODMOW_ZWOLNIENIA, *KODY_ODMOW_IMPORTU, *KODY_ODMOW_POJAZDU)

__all__ = [
    "KODY_ODMOW",
    "adnotacje",
    "dzien_kursu",
    "moment",
    "moment_media_najem",
    "moment_wdt",
    "ocen_przelew",
    "okres_korekty_zakupu",
    "ostatni_dzien_ebc",
    "przelicz",
    "rachunek_banku",
    "sprawdz_dzien_wykazu",
    "sprawdz_import",
    "wymagaj_importu",
    "zapisz_rachunek_banku",
    "zmien_zasade_kursu",
]
