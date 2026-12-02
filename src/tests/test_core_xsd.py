"""Kryterium akceptacji walidator XSD odrzuca celowo zepsuty XML
i przyjmuje przykładowy poprawny."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.core.xsd import WalidatorXSD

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
