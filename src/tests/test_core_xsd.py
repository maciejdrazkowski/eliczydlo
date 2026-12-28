"""Kryterium akceptacji walidator XSD odrzuca celowo zepsuty XML
i przyjmuje przykładowy poprawny."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import xmlschema

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from tests.test_import_historii_fa3 import faktura_xml

FIXTURES = Path(__file__).parent / "fixtures"

XML_POPRAWNY = """<?xml version="1.0" encoding="UTF-8"?>
<Dokument xmlns="urn:eliczydlo:test:1">
    <Nip>1122003017</Nip>
    <Kwota>1234.56</Kwota>
</Dokument>
"""

# Celowo zepsuty: brakuje wymaganego elementu <Kwota> i jest nieznany
# element <Cos>.
XML_ZEPSUTY = """<?xml version="1.0" encoding="UTF-8"?>
<Dokument xmlns="urn:eliczydlo:test:1">
    <Nip>1122003017</Nip>
    <Cos>nie powinno tu być</Cos>
</Dokument>
"""


@pytest.fixture
def walidator() -> WalidatorXSD:
    return WalidatorXSD(FIXTURES / "test_schema.xsd")


def test_przyjmuje_poprawny_xml(walidator: WalidatorXSD):
    wynik = walidator.waliduj(XML_POPRAWNY)
    assert wynik.ok
    assert wynik.bledy == []


def test_odrzuca_zepsuty_xml(walidator: WalidatorXSD):
    wynik = walidator.waliduj(XML_ZEPSUTY)
    assert not wynik.ok
    assert len(wynik.bledy) > 0


def test_waliduj_lub_wyjatek_rzuca_na_zepsutym(walidator: WalidatorXSD):
    import xmlschema

    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(XML_ZEPSUTY)


def test_waliduj_lub_wyjatek_przechodzi_na_poprawnym(walidator: WalidatorXSD):
    walidator.waliduj_lub_wyjatek(XML_POPRAWNY)  # nie rzuca


def test_dwa_walidatory_tej_samej_schemy_buduja_ja_raz(tmp_path, monkeypatch):
    """Partia plików FA(3) tworzy walidator na każdy plik; kompilacja tej samej schemy ma być jedna.
    Kopia w `tmp_path` to świeża ścieżka, więc wynik nie zależy od tego, co wcześniej trafiło do pamięci podręcznej."""
    sciezka = tmp_path / "test_schema.xsd"
    shutil.copyfile(FIXTURES / "test_schema.xsd", sciezka)
    budowy: list[object] = []
    prawdziwy = xmlschema.XMLSchema

    def liczony(*args, **kwargs):
        budowy.append(args[0])
        return prawdziwy(*args, **kwargs)

    monkeypatch.setattr(xmlschema, "XMLSchema", liczony)

    assert WalidatorXSD(sciezka).waliduj(XML_POPRAWNY).ok
    assert not WalidatorXSD(sciezka).waliduj(XML_ZEPSUTY).ok
    assert len(budowy) == 1


def test_wspolna_schema_fa3_w_wielu_watkach_to_jeden_obiekt_i_te_same_wyniki():
    """Walidatory FA(3) z wielu wątków dzielą jeden obiekt schemy i dają ten sam wynik na poprawnym i zepsutym dokumencie."""
    sciezka = SCHEMATY_XSD_DOMYSLNE / "schemat_FA(3)_v1-0E.xsd"
    xml_poprawny = faktura_xml("FV/2025/1")
    xml_zepsuty = b'<Faktura xmlns="urn:cos:innego"><Zle/></Faktura>'
    # Pierwsza budowa w wątku głównym: późniejsze wywołania trafiają w pamięć podręczną, więc równoległa budowa nie tworzy drugiej kopii.
    WalidatorXSD(sciezka)

    def sprawdz(_: int) -> tuple[object, bool, bool]:
        walidator = WalidatorXSD(sciezka)
        return walidator._schema, walidator.waliduj(xml_poprawny).ok, walidator.waliduj(xml_zepsuty).ok

    with ThreadPoolExecutor(max_workers=8) as pula:
        wyniki = list(pula.map(sprawdz, range(16)))

    pierwsza = wyniki[0][0]
    assert all(schemat is pierwsza for schemat, _, _ in wyniki)
    assert {(poprawny, zepsuty) for _, poprawny, zepsuty in wyniki} == {(True, False)}
