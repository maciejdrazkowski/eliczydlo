"""Usługi modułu vat. Każdy temat ma własny plik `usluga_<temat>.py`, a ten plik tylko je eksportuje."""

from __future__ import annotations

from eliczydlo.moduly.vat.usluga_moment import adnotacje, moment
from eliczydlo.moduly.vat.usluga_odliczenie import okres_korekty_zakupu
from eliczydlo.moduly.vat.usluga_przeliczenie import moment_wdt, ostatni_dzien_ebc, przelicz
from eliczydlo.moduly.vat.usluga_zwolnienie import KODY_ODMOW as KODY_ODMOW_ZWOLNIENIA

KODY_ODMOW: tuple[str, ...] = (*KODY_ODMOW_ZWOLNIENIA,)

__all__ = ["KODY_ODMOW", "adnotacje", "moment", "moment_wdt", "okres_korekty_zakupu", "ostatni_dzien_ebc", "przelicz"]
