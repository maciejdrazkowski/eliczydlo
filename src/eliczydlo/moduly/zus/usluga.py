"""Usługa modułu zus: publiczne funkcje tytułu podlegania, kody odmów i zobowiązania dla spisu."""

from __future__ import annotations

from collections.abc import Callable

from eliczydlo.moduly.zus import usluga_krus_iwa, usluga_mzp, usluga_zgloszenia
from eliczydlo.moduly.zus.reguly import KODY_ODMOW
from eliczydlo.moduly.zus.usluga_pelny_zus import pelny_zus_od_danych
from eliczydlo.moduly.zus.usluga_spoleczne import (
    podstawa_czesci_miesiaca,
    skladki_spoleczne,
    skladki_spoleczne_okresu,
)
from eliczydlo.moduly.zus.usluga_stopa import dane_stopy_osoby, stopa_firmy
from eliczydlo.moduly.zus.usluga_tytul import podglad_zapisz_rodzaj_renty, podleganie, zapisz_rodzaj_renty
from eliczydlo.moduly.zus.usluga_zdrowotna_dane import zdrowotna_od_danych, zdrowotna_wspolnika_roku
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

__all__ = [
    "KODY_ODMOW",
    "dane_stopy_osoby",
    "podglad_zapisz_rodzaj_renty",
    "podleganie",
    "podstawa_czesci_miesiaca",
    "skladki_spoleczne",
    "skladki_spoleczne_okresu",
    "stopa_firmy",
    "zapisz_rodzaj_renty",
    "pelny_zus_od_danych",
    "zdrowotna_od_danych",
    "zdrowotna_wspolnika_roku",
    "zobowiazania",
]

# Każdy krok, który ma zobowiązania właściciela, dopisuje tu swoją część.
CZESCI: tuple[Callable[[Kontekst, Okres], tuple[Zobowiazanie, ...]], ...] = (
    usluga_zgloszenia.zobowiazania_zgloszen,
    usluga_krus_iwa.zobowiazania_iwa,
    usluga_mzp.zobowiazania_mzp,
)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    return tuple(zobowiazanie for czesc in CZESCI for zobowiazanie in czesc(k, okres))
