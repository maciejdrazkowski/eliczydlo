"""Zwolnienia z wakacji składkowych: czy miesiąc jest zwolniony i czy zwolnienie obejmuje chorobowe.

Sam wniosek nie zwalnia, zwalnia dopiero rozstrzygnięcie ZUS, bo o zwolnieniu decyduje ZUS.
"""

from __future__ import annotations

from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres

RODZAJ_ROZSTRZYGNIECIA = "zus.wakacje_rozstrzygniecie"
KOD_WAKACJI = "wakacje"
PRZYZNANE_Z_CHOROBOWYM = "przyznane_z_chorobowym"
PRZYZNANE_BEZ_CHOROBOWEGO = "przyznane_bez_chorobowego"


def miesiac_zwolniony(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    return _wartosc_rozstrzygniecia(k, osoba_id, miesiac) in (PRZYZNANE_Z_CHOROBOWYM, PRZYZNANE_BEZ_CHOROBOWEGO)


def chorobowe_zwolnione(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    return _wartosc_rozstrzygniecia(k, osoba_id, miesiac) == PRZYZNANE_Z_CHOROBOWYM


def _wartosc_rozstrzygniecia(k: Kontekst, osoba_id: int, miesiac: Okres) -> str | None:
    wpis = oswiadczenie(k, RODZAJ_ROZSTRZYGNIECIA, KOD_WAKACJI, miesiac, osoba_id)
    return None if wpis is None else wpis.wartosc
