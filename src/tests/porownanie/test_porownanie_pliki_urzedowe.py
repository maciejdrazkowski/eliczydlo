"""Z6 na opisach plików do urzędów: jeden opis, schematy dokumentów, przykłady i pytania.

Testy bez przykładów XML nie wywołują xmlschema. Testy z walidacją XML wymagają zainstalowanego xmlschema.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from pathlib import Path

import pytest

from porownanie import pliki_urzedowe as pu

PYTANIA = frozenset({"vat.jpk_plik"})
DOWOD = "src/tests/test_pliki.py::test_rowny"
NAGLOWEK_XSD = '<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
XSD_DOKUMENT = NAGLOWEK_XSD + '  <xs:element name="Plik" type="xs:decimal"/>\n</xs:schema>\n'
XSD_SLOWNIK = NAGLOWEK_XSD + '  <xs:simpleType name="Kod"><xs:restriction base="xs:string"/></xs:simpleType>\n</xs:schema>\n'
XSD_Z_IMPORTEM = (
    NAGLOWEK_XSD
    + '  <xs:import schemaLocation="http://przyklad.pl/brak.xsd"/>\n'
    + '  <xs:element name="Plik" type="xs:decimal"/>\n</xs:schema>\n'
)
XSD_LISTA = (
    NAGLOWEK_XSD
    + '  <xs:element name="Plik"><xs:complexType><xs:sequence>\n'
    + '    <xs:element name="a" type="xs:decimal" maxOccurs="unbounded"/>\n'
    + "  </xs:sequence></xs:complexType></xs:element>\n</xs:schema>\n"
)
XML_DOBRY = "<Plik>1.00</Plik>\n"


@dataclass
class Katalogi:
    przyklady: Path
    schematy: Path
    wspolne: Path
    repo: Path


@pytest.fixture
def katalogi(tmp_path: Path) -> Katalogi:
    wynik = Katalogi(
        przyklady=tmp_path / "przyklady",
        schematy=tmp_path / "schematy",
        wspolne=tmp_path / "wspolne",
        repo=tmp_path / "repo",
    )
    for katalog in (wynik.przyklady, wynik.schematy, wynik.wspolne):
        katalog.mkdir()
    (wynik.repo / "src" / "tests").mkdir(parents=True)
    (wynik.repo / "src" / "tests" / "test_pliki.py").write_text("def test_rowny():\n    pass\n", encoding="utf-8")
    return wynik


def _dobry(k: Katalogi) -> None:
    # Przykład, który wymienia `_dokument`. Bez niego brak przykładu zasłaniałby testowany brak.
    (k.przyklady / "dobry.xml").write_text(XML_DOBRY, encoding="utf-8")


def _dokument(
    schemat: str = "JPK.xsd",
    przyklady: tuple[str, ...] = ("dobry.xml",),
    dowod: str = DOWOD,
    pytanie: str = "vat.jpk_plik",
) -> pu.Dokument:
    return pu.Dokument(rodzaj="JPK", schemat=schemat, przyklady=przyklady, dowod=dowod, pytanie=pytanie)


def _opis(*dokumenty: pu.Dokument) -> pu.OpisPlikow:
    return pu.OpisPlikow(brak_plikow="", dokumenty=dokumenty)


def _braki(k: Katalogi, opis: pu.OpisPlikow, pytania: frozenset[str] = PYTANIA) -> tuple[str, ...]:
    return pu.braki(opis, k.przyklady, k.schematy, k.wspolne, pytania, k.repo)


# Odczyt opisu


def test_wczytaj_brak_plikow(tmp_path: Path) -> None:
    plik = tmp_path / "opis.toml"
    plik.write_text('brak_plikow = "Pisma składa użytkownik sam."\n', encoding="utf-8")

    assert pu.wczytaj(plik) == pu.OpisPlikow(brak_plikow="Pisma składa użytkownik sam.", dokumenty=())


def test_wczytaj_dokument(tmp_path: Path) -> None:
    plik = tmp_path / "opis.toml"
    plik.write_text(
        '[[dokument]]\nrodzaj = "JPK_V7M"\nschemat = "JPK.xsd"\nprzyklady = ["a.xml", "b.xml"]\n'
        'dowod = "src/tests/test_x.py::test_y"\npytanie = "vat.jpk_plik"\n',
        encoding="utf-8",
    )

    assert pu.wczytaj(plik) == pu.OpisPlikow(
        brak_plikow="",
        dokumenty=(
            pu.Dokument(
                rodzaj="JPK_V7M",
                schemat="JPK.xsd",
                przyklady=("a.xml", "b.xml"),
                dowod="src/tests/test_x.py::test_y",
                pytanie="vat.jpk_plik",
            ),
        ),
    )


@pytest.mark.parametrize(
    ("tekst", "oczekiwany"),
    [
        pytest.param(
            'brak_plikow = "x"\n[[dokument]]\nrodzaj = "JPK"\nschemat = "a.xsd"\nprzyklady = ["a.xml"]\n'
            'dowod = "d"\npytanie = "p"\n',
            "oba warianty",
            id="oba-warianty",
        ),
        pytest.param("", "ani brak_plikow, ani dokument", id="zaden"),
        pytest.param('brak_plikow = " "\n', "puste pole brak_plikow", id="puste-brak-plikow"),
        pytest.param('inny = 1\nbrak_plikow = "x"\n', "nieznany klucz inny", id="nieznany-klucz"),
        pytest.param(
            '[[dokument]]\nrodzaj = ""\nschemat = "a.xsd"\nprzyklady = ["a.xml"]\ndowod = "d"\npytanie = "p"\n',
            "pole rodzaj puste",
            id="puste-rodzaj",
        ),
        pytest.param(
            '[[dokument]]\nrodzaj = "JPK"\nschemat = "a.xsd"\nprzyklady = []\ndowod = "d"\npytanie = "p"\n',
            "pole przyklady",
            id="puste-przyklady",
        ),
        pytest.param(
            '[[dokument]]\nrodzaj = "JPK"\nschemat = "a.xsd"\nprzyklady = ["a.xml"]\ndowod = "d"\npytanie = "p"\n'
            "xyz = 1\n",
            "nieznany klucz xyz w dokumencie",
            id="nieznany-klucz-dokumentu",
        ),
    ],
)
def test_zly_opis_daje_valueerror(tmp_path: Path, tekst: str, oczekiwany: str) -> None:
    plik = tmp_path / "opis.toml"
    plik.write_text(tekst, encoding="utf-8")

    with pytest.raises(ValueError, match=oczekiwany):
        pu.wczytaj(plik)


# Braki bez walidacji XML: przykłady są puste albo nie istnieją, więc xmlschema się nie uruchamia


def test_brak_plikow_i_sam_slownik_w_schematach_nie_ma_braku(katalogi: Katalogi) -> None:
    (katalogi.schematy / "Kody.xsd").write_text(XSD_SLOWNIK, encoding="utf-8")
    opis = pu.OpisPlikow(brak_plikow="Pisma składa użytkownik sam.", dokumenty=())

    assert _braki(katalogi, opis) == ()


def test_brak_plikow_przy_xsd_dokumentu_daje_brak(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")
    opis = pu.OpisPlikow(brak_plikow="Pisma składa użytkownik sam.", dokumenty=())

    assert _braki(katalogi, opis) == ("opis mówi o braku plików, a JPK.xsd jest schematem dokumentu",)


def test_xsd_i_xml_spoza_opisu_daja_po_jednym_braku(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")
    (katalogi.schematy / "Obcy.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")
    (katalogi.przyklady / "obcy.xml").write_text(XML_DOBRY, encoding="utf-8")

    assert _braki(katalogi, _opis(_dokument(przyklady=()))) == (
        "schemat Obcy.xsd nie należy do żadnego dokumentu",
        "przykład obcy.xml nie należy do żadnego dokumentu",
    )


def test_brak_schematu_dokumentu(katalogi: Katalogi) -> None:
    assert _braki(katalogi, _opis(_dokument(schemat="Nie.xsd", przyklady=()))) == ("JPK: brak schematu Nie.xsd",)


def test_import_spoza_katalogow_nie_laczy_sie_z_siecia(katalogi: Katalogi, monkeypatch: pytest.MonkeyPatch) -> None:
    def bez_sieci(*args: object, **kwargs: object) -> None:
        raise AssertionError("połączenie sieciowe")

    monkeypatch.setattr(socket, "socket", bez_sieci)
    (katalogi.schematy / "JPK.xsd").write_text(XSD_Z_IMPORTEM, encoding="utf-8")
    _dobry(katalogi)

    assert _braki(katalogi, _opis(_dokument())) == ("schemat JPK.xsd potrzebuje brak.xsd, którego nie ma",)


def test_zly_dowod_daje_brak(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")

    braki = _braki(katalogi, _opis(_dokument(dowod="src/tests/test_pliki.py::test_brak", przyklady=())))

    assert braki == ("JPK: nie ma testu src/tests/test_pliki.py::test_brak",)


def test_pytanie_ktorego_nikt_nie_zada_daje_brak(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")

    braki = _braki(katalogi, _opis(_dokument(pytanie="vat.nikt", przyklady=())))

    assert braki == ("JPK: żadna fikcyjna firma nie pyta o vat.nikt",)


def test_brak_przykladu_daje_brak(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")

    assert _braki(katalogi, _opis(_dokument(przyklady=("nie_ma.xml",)))) == ("JPK: brak przykładu nie_ma.xml",)


# Braki z walidacją XML: wymagają xmlschema


def test_dobry_przyklad_przechodzi_xsd(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")
    _dobry(katalogi)

    assert _braki(katalogi, _opis(_dokument())) == ()


@pytest.mark.parametrize(
    ("nazwa", "tresc"),
    [
        pytest.param("kwota.xml", "<Plik>abc</Plik>\n", id="kwota-abc"),
        pytest.param("inny.xml", "<Inny>1.00</Inny>\n", id="inny-korzen"),
        pytest.param("ucieta.xml", "<Plik>1.00\n", id="uciety-xml"),
    ],
)
def test_zly_przyklad_daje_brak_z_nazwa_pliku(katalogi: Katalogi, nazwa: str, tresc: str) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_DOKUMENT, encoding="utf-8")
    (katalogi.przyklady / nazwa).write_text(tresc, encoding="utf-8")
    _dobry(katalogi)

    braki = _braki(katalogi, _opis(_dokument(przyklady=("dobry.xml", nazwa))))

    assert braki
    assert all(brak.startswith(f"{nazwa}: ") for brak in braki)


def test_blad_xsd_ma_limit_piecu_pozycji(katalogi: Katalogi) -> None:
    (katalogi.schematy / "JPK.xsd").write_text(XSD_LISTA, encoding="utf-8")
    (katalogi.przyklady / "lista.xml").write_text("<Plik>" + "<a>x</a>" * 7 + "</Plik>\n", encoding="utf-8")

    braki = _braki(katalogi, _opis(_dokument(przyklady=("lista.xml",))))

    assert len(braki) == 5
    assert all(brak.startswith("lista.xml: ") for brak in braki)


def test_import_z_katalogu_wspolnego_przechodzi_xsd(katalogi: Katalogi) -> None:
    # Import bez `namespace` wymaga schematu bez przestrzeni nazw, więc wspólny schemat ma własną przestrzeń.
    (katalogi.wspolne / "wspolny.xsd").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:wspolny">\n'
        '  <xs:simpleType name="Kwota"><xs:restriction base="xs:decimal"/></xs:simpleType>\n</xs:schema>\n',
        encoding="utf-8",
    )
    (katalogi.schematy / "JPK.xsd").write_text(
        NAGLOWEK_XSD
        + '  <xs:import namespace="urn:wspolny" schemaLocation="http://przyklad.pl/wspolny.xsd"/>\n'
        + '  <xs:element name="Plik" type="xs:decimal"/>\n</xs:schema>\n',
        encoding="utf-8",
    )
    _dobry(katalogi)

    assert _braki(katalogi, _opis(_dokument())) == ()
