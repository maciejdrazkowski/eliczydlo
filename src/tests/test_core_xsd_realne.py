"""Sprawdza, że realne schemy pobrane w (`eliczydlo/core/
schematy_xsd/`, patrz README.md tam) kompilują się bez błędu przez
xmlschema — to jedyna automatyczna część weryfikacji "pobranie i
zapisanie aktualnych schem".

Osobno od test_core_xsd.py (który testuje logikę WalidatorXSD na małej
fixture'owej schemie, celowo niezależnie od tych plików).

Kompilacja idzie przez `WalidatorXSD` (nie gołe `xmlschema.XMLSchema`),
więc korzysta z lokalnej rezolucji importów/include'ów (`uri_mapper=` w
`core/xsd.py`) — ten test też działa offline, patrz
`test_core_xsd_offline.py` dla dedykowanego, deterministycznego dowodu
tego zachowania (sieć tam jest jawnie zablokowana).

`XSD_DIR` czyta `core.config.SCHEMATY_XSD_DOMYSLNE` zamiast
liczyć ścieżkę ręcznie — dzięki temu ten test jest też pośrednim dowodem,
że katalog, na który wskazuje domyślna wartość `Konfiguracja.sciezka
("xsd")`, to NAPRAWDĘ ten sam katalog, z którego korzystają testy."""

from __future__ import annotations

import pytest

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD

XSD_DIR = SCHEMATY_XSD_DOMYSLNE

SCHEMY = [
    "schemat_FA(3)_v1-0E.xsd",
    "upo-v4-3.xsd",
    "JPK_V7M(3)_schemat.xsd",
    "JPK_V7K(3)_schemat.xsd",
    "JPK_PKPiR(3).xsd",
    "JPK_ST(1)_v1-2.xsd",
]


@pytest.mark.parametrize("nazwa_pliku", SCHEMY)
def test_realna_schema_kompiluje_sie(nazwa_pliku: str):
    sciezka = XSD_DIR / nazwa_pliku
    assert sciezka.is_file(), f"Brak pliku {sciezka} — patrz {XSD_DIR / 'README.md'}"
    walidator = WalidatorXSD(sciezka)
    assert walidator.target_namespace
