"""Schemat PIT-36(32) wzór 3-1E: ładuje się bez sieci i odrzuca obcy dokument.

Schemat głównego zeznania wskazuje elementy wszystkich załączników wzoru
14405, więc kompilacja udaje się tylko wtedy, gdy każdy zdalny import
rozwiązuje się lokalnie. Sieć jest zablokowana w każdym teście.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

import pytest
import xmlschema
import xmlschema.resources.xml_resource as xmlschema_xml_resource

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD

XSD_DIR = SCHEMATY_XSD_DOMYSLNE
SCHEMAT_PIT36 = XSD_DIR / "PIT-36(32)_v3-1E_schemat.xsd"
NAMESPACE_PIT36 = "http://crd.gov.pl/wzor/2026/10/13/14405/"


@pytest.fixture(autouse=True)
def zablokuj_siec(monkeypatch):
    prawdziwy_urlopen = xmlschema_xml_resource.urlopen

    def zablokowany(url, *args, **kwargs):
        cel = url.full_url if isinstance(url, urllib.request.Request) else url
        if isinstance(cel, str) and cel.startswith(("http://", "https://")):
            raise urllib.error.URLError(f"SIEĆ ZABLOKOWANA W TEŚCIE: {cel}")
        return prawdziwy_urlopen(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", zablokowany)
    monkeypatch.setattr(xmlschema_xml_resource, "urlopen", zablokowany)


def test_pit36_plik_schematu_jest_w_repo():
    assert SCHEMAT_PIT36.is_file(), f"Brak {SCHEMAT_PIT36}; opis w {XSD_DIR / 'README.md'}"


def test_pit36_laduje_sie_offline_z_wlasciwa_przestrzenia_nazw():
    walidator = WalidatorXSD(SCHEMAT_PIT36)
    assert walidator.target_namespace == NAMESPACE_PIT36


def test_pit36_odrzuca_dokument_z_obca_przestrzenia_nazw():
    walidator = WalidatorXSD(SCHEMAT_PIT36)
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(b'<Deklaracja xmlns="urn:cos:innego"/>')


def test_pit36_odrzuca_dokument_bez_wymaganego_korzenia_z_wzoru():
    walidator = WalidatorXSD(SCHEMAT_PIT36)
    xml = f'<Deklaracja xmlns="{NAMESPACE_PIT36}"/>'.encode("utf-8")
    wynik = walidator.waliduj(xml)
    assert not wynik.ok
    assert wynik.bledy
