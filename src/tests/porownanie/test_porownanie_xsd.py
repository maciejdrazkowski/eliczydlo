"""Zależności schematów XSD: rozwiązywanie lokalne, brak sieci i nazwy po odkodowaniu.

Nie wymaga xmlschema, bo `zaleznosci` czyta tylko drzewo XML schematu.
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from porownanie import xsd

NAGLOWEK = '<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'


def _schemat(*importy: str) -> str:
    return NAGLOWEK + "".join(f'  <xs:import schemaLocation="{adres}"/>\n' for adres in importy) + "</xs:schema>\n"


@pytest.fixture
def katalogi(tmp_path: Path) -> tuple[Path, Path]:
    schematy = tmp_path / "schematy"
    wspolne = tmp_path / "wspolne"
    schematy.mkdir()
    wspolne.mkdir()
    return schematy, wspolne


def test_zaleznosci_daje_uzyte_pliki_i_brakujace(katalogi: tuple[Path, Path]) -> None:
    schematy, wspolne = katalogi
    (schematy / "JPK.xsd").write_text(_schemat("a.xsd", "http://przyklad.pl/b.xsd"), encoding="utf-8")
    (schematy / "a.xsd").write_text(_schemat(), encoding="utf-8")

    uzyte, braki = xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))

    assert uzyte == frozenset({"JPK.xsd", "a.xsd"})
    assert braki == ("b.xsd",)


def test_zaleznosci_ida_rekurencyjnie_do_katalogu_wspolnego(katalogi: tuple[Path, Path]) -> None:
    schematy, wspolne = katalogi
    (schematy / "JPK.xsd").write_text(_schemat("a.xsd"), encoding="utf-8")
    (schematy / "a.xsd").write_text(_schemat("http://przyklad.pl/c.xsd"), encoding="utf-8")
    (wspolne / "c.xsd").write_text(_schemat(), encoding="utf-8")

    uzyte, braki = xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))

    assert uzyte == frozenset({"JPK.xsd", "a.xsd", "c.xsd"})
    assert braki == ()


def test_nazwa_zaleznosci_jest_odkodowana(katalogi: tuple[Path, Path]) -> None:
    schematy, wspolne = katalogi
    (schematy / "JPK.xsd").write_text(_schemat("http://przyklad.pl/JPK_V7M%283%29.xsd"), encoding="utf-8")

    _, braki = xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))

    assert braki == ("JPK_V7M(3).xsd",)


def test_import_bez_adresu_nie_jest_zaleznoscia(katalogi: tuple[Path, Path]) -> None:
    schematy, wspolne = katalogi
    (schematy / "JPK.xsd").write_text(
        NAGLOWEK + '  <xs:import namespace="urn:x"/>\n</xs:schema>\n',
        encoding="utf-8",
    )

    uzyte, braki = xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))

    assert uzyte == frozenset({"JPK.xsd"})
    assert braki == ()


def test_zaleznosci_nie_laczy_sie_z_siecia(katalogi: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    schematy, wspolne = katalogi

    def bez_sieci(*args: object, **kwargs: object) -> None:
        raise AssertionError("połączenie sieciowe")

    monkeypatch.setattr(socket, "socket", bez_sieci)
    (schematy / "JPK.xsd").write_text(_schemat("http://przyklad.pl/brak.xsd"), encoding="utf-8")

    _, braki = xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))

    assert braki == ("brak.xsd",)


def test_zepsuty_schemat_daje_valueerror(katalogi: tuple[Path, Path]) -> None:
    schematy, wspolne = katalogi
    (schematy / "JPK.xsd").write_text("<xs:schema", encoding="utf-8")

    with pytest.raises(ValueError, match="JPK.xsd"):
        xsd.zaleznosci(schematy / "JPK.xsd", (schematy, wspolne))
