"""Wybory i kody odmów modułu cit: składa wybory z plików tematycznych, a ten plik tylko je zbiera."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane import DaneRokPodatkowy
from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.reguly_rok import KODY_ODMOW as KODY_ODMOW_ROK
from eliczydlo.moduly.cit.reguly_rok import WYBORY as WYBORY_ROK
from eliczydlo.moduly.cit.reguly_uproszczenia_tp import WYBOR_POZYCZKI, WYBOR_USLUGI
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[Wybor[DaneUslugNiskiejWartosci] | Wybor[DanePozyczkiTp] | Wybor[DaneRokPodatkowy], ...] = (
    WYBOR_USLUGI,
    WYBOR_POZYCZKI,
    *WYBORY_ROK,
)

# Odmowy uproszczeń cen transferowych zapisane są w regułach, więc ich kody trzymamy razem z nimi.
KODY_ODMOW: tuple[str, ...] = (
    "cit.tp_brak_kraju",
    "cit.tp_uslugi_brak_wartosci",
    "cit.tp_pozyczka_brak_stopy",
    *KODY_ODMOW_ROK,
)
