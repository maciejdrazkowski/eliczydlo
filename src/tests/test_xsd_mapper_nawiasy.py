"""Mapa adresów schematów XSD na pliki lokalne (`core.xsd`): adresy PIT mają
nawiasy zapisane jako `%28`/`%29`, a pliki leżą z nawiasami. Bez dekodowania
walidacja zeznania PIT-36L szła do sieci (crd.gov.pl), a na stronie, która
sieci nie ma, kończyła się odmową."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from eliczydlo.core import xsd
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE

_ADRES = (
    "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36X/"
    "PIT_B%2823%29_Z36X_v1-0E.xsd"
)


def test_adres_z_zakodowanymi_nawiasami_trafia_w_plik_lokalny():
    mapuj = xsd._lokalny_uri_mapper(SCHEMATY_XSD_DOMYSLNE)

    wynik = mapuj(_ADRES)

    assert wynik.startswith("file:///")
    assert Path(wynik.removeprefix("file:///").replace("%28", "(").replace("%29", ")")).name == (
        "PIT_B(23)_Z36X_v1-0E.xsd"
    )


def test_adres_bez_lokalnego_pliku_przechodzi_bez_zmian(tmp_path: Path):
    assert xsd._lokalny_uri_mapper(tmp_path)(_ADRES) == _ADRES


def test_schemat_zeznania_pit36l_buduje_sie_bez_sieci(monkeypatch: pytest.MonkeyPatch):
    def odmowa(*_args, **_kwargs):
        raise OSError("sieć zablokowana w teście")

    monkeypatch.setattr(socket.socket, "connect", odmowa)
    monkeypatch.setattr(socket, "getaddrinfo", odmowa)

    walidator = xsd.WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-36L(21)_v2-0E_schemat.xsd")

    assert walidator.target_namespace


@pytest.mark.parametrize(
    "nazwa",
    ["%2E%2E%2Fsekret.xsd", "..%2Fsekret.xsd", "%5C..%5Csekret.xsd", "a%2Fb.xsd", "a%5Cb.xsd"],
)
def test_nazwa_wychodzaca_z_katalogu_po_dekodowaniu_nie_jest_mapowana(tmp_path: Path, nazwa: str):
    """`%2F..%2F` i `%5C` po `unquote` dawałyby ścieżkę poza katalogiem schematów."""
    (tmp_path.parent / "sekret.xsd").write_text("<x/>", encoding="utf-8")
    adres = f"http://crd.gov.pl/xml/{nazwa}"

    assert xsd._lokalny_uri_mapper(tmp_path)(adres) == adres
