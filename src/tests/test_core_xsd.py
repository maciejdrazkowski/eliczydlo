"""Kryterium akceptacji walidator XSD odrzuca celowo zepsuty XML
i przyjmuje przykładowy poprawny."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import xmlschema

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


def test_wspolna_schema_daje_te_same_wyniki_z_wielu_watkow(tmp_path):
    """Pamięć podręczna schemy jest współdzielona przez wątki; każdy wątek ma dostać ten sam wynik walidacji."""
    sciezka = tmp_path / "test_schema.xsd"
    shutil.copyfile(FIXTURES / "test_schema.xsd", sciezka)

    def sprawdz(_: int) -> tuple[bool, bool]:
        walidator = WalidatorXSD(sciezka)
        return walidator.waliduj(XML_POPRAWNY).ok, walidator.waliduj(XML_ZEPSUTY).ok

    with ThreadPoolExecutor(max_workers=8) as pula:
        wyniki = set(pula.map(sprawdz, range(200)))

    assert wyniki == {(True, False)}
