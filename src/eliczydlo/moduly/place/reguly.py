"""Zbiorcze reguły modułu place: kody odmów, które spis programu zbiera z pozostałych kroków."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.place.reguly_fundusze import WYBOR_FUNDUSZY
from eliczydlo.moduly.place.reguly_kadry import WYBOR_BADAN, WYBOR_REGULAMINOW
from eliczydlo.moduly.place.reguly_pozycja import WYBOR_MINIMUM_GODZINOWE, WYBOR_MINIMUM_MIESIECZNE, WYBOR_POZYCJI
from eliczydlo.moduly.place.reguly_skladki import SKLADKI_SPOLECZNE
from eliczydlo.moduly.place.reguly_student import WYBOR_STUDENTA
from eliczydlo.moduly.place.reguly_tytul import WYBOR_TYTULU
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "place.orzeczenie_otwarte",
    "place.status_naklada_sie",
    "place.status_wycofany",
    "place.powod_pusty",
    "place.stopa_poza_zakresem",
    "place.stopa_bez_konca",
    "place.stopa_pozniejsza",
    "place.brak_podstawy_innego_tytulu",
    "place.brak_kolejnosci_tytulow",
    "place.zwolnienie_fp_bez_daty",
    "place.student_26",
    "place.umowa_kup",
    "place.umowa_wymiar",
    "place.umowa_norma",
    "place.umowa_skladki",
    "place.umowa_oswiadczenie",
    "place.umowa_pit2",
    "place.kontrakt_menedzerski",
    "place.brak_umowy",
    "place.brak_wymiaru",
    "place.zwolnienie_mlodzi",
    "place.zwolnienie_rok",
    "place.zwolnienie_rok_brak",
    "place.zwolnienie_dane",
    "place.brak_zwolnienia",
)

WYBORY: tuple[Wybor[Never], ...] = (
    SKLADKI_SPOLECZNE,
    WYBOR_FUNDUSZY,
    WYBOR_STUDENTA,
    WYBOR_TYTULU,
    WYBOR_POZYCJI,
    WYBOR_MINIMUM_GODZINOWE,
    WYBOR_MINIMUM_MIESIECZNE,
    WYBOR_REGULAMINOW,
    WYBOR_BADAN,
)
