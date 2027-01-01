"""Poprawki z recenzji H05 w imporcie FA(3) do `faktura_import`.

* nabywca bez polskiego NIP-u (BrakID, KodUE + NrVatUE) wchodzi do rejestru i nie
  blokuje całej partii (migracja 0278),
* plik, którego sprzedawca to nie ta firma, odmawia w podglądzie.

Pliki buduje `faktura_xml` z `test_import_historii_fa3` (zgodne ze schemą), a wariant
nabywcy wpisuje się przez podmianę elementu NIP w tym samym miejscu sekwencji.
"""

from __future__ import annotations

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.import_historii.fa3 import NS_MAIN
from eliczydlo.uslugi.import_historii import podglad_faktur_fa3, zatwierdz_faktury_fa3
from tests.stare_fikstury import kontekst_testowy
from tests.test_import_historii_fa3 import faktura_xml
from tests.test_uslugi_import_historii import _partia, srodowisko  # noqa: F401  (fixture)

_NS = {"f": NS_MAIN}


def _nabywca_bez_nip(xml: bytes, *nowe: tuple[str, str]) -> bytes:
    """Zastępuje NIP nabywcy elementami (nazwa, tekst) w tym samym miejscu sekwencji."""
    drzewo = etree.fromstring(xml)
    dane = drzewo.find("f:Podmiot2/f:DaneIdentyfikacyjne", _NS)
    nip = dane.find("f:NIP", _NS)
    indeks = list(dane).index(nip)
    dane.remove(nip)
    for przesuniecie, (nazwa, tekst) in enumerate(nowe):
        element = etree.Element(f"{{{NS_MAIN}}}{nazwa}")
        element.text = tekst
        dane.insert(indeks + przesuniecie, element)
    return etree.tostring(drzewo, xml_declaration=True, encoding="utf-8")


def _sprzedawca_inny(xml: bytes) -> bytes:
    drzewo = etree.fromstring(xml)
    drzewo.find("f:Podmiot1/f:DaneIdentyfikacyjne/f:NIP", _NS).text = "5555555555"
    return etree.tostring(drzewo, xml_declaration=True, encoding="utf-8")


def _rejestr(conn) -> list[tuple]:
    return conn.execute(
        "SELECT numer, nabywca_nip, nabywca_identyfikator FROM faktura_import ORDER BY id"
    ).fetchall()


def test_konsument_z_brakid_wchodzi_do_rejestru(srodowisko):
    cfg, conn = srodowisko
    xml = _nabywca_bez_nip(faktura_xml("FV/2025/1"), ("BrakID", "1"))

    wynik = zatwierdz_faktury_fa3(
        cfg, conn, _partia(("konsument.xml", xml)), kontekst=kontekst_testowy()
    )

    assert [w.numer for w in wynik.importowane] == ["FV/2025/1"]
    assert _rejestr(conn) == [("FV/2025/1", None, "BRAK")]


def test_nabywca_ue_wchodzi_z_identyfikatorem_vat_ue(srodowisko):
    cfg, conn = srodowisko
    xml = _nabywca_bez_nip(faktura_xml("FV/2025/2"), ("KodUE", "DE"), ("NrVatUE", "123456789"))

    zatwierdz_faktury_fa3(cfg, conn, _partia(("ue.xml", xml)), kontekst=kontekst_testowy())

    assert _rejestr(conn) == [("FV/2025/2", None, "UE DE 123456789")]


def test_partia_z_nabywca_bez_nip_nie_pada_w_calosci(srodowisko):
    """Wcześniej jedna faktura bez NIP-u wycofywała transakcję całej partii (NOT NULL)."""
    cfg, conn = srodowisko
    z_nip = faktura_xml("FV/2025/3")
    bez_nip = _nabywca_bez_nip(faktura_xml("FV/2025/4"), ("BrakID", "1"))

    zatwierdz_faktury_fa3(
        cfg,
        conn,
        _partia(("a.xml", z_nip), ("b.xml", bez_nip)),
        kontekst=kontekst_testowy(),
    )

    assert [r[0] for r in _rejestr(conn)] == ["FV/2025/3", "FV/2025/4"]


def test_ponowny_import_konsumenta_to_duplikat(srodowisko):
    cfg, conn = srodowisko
    xml = _nabywca_bez_nip(faktura_xml("FV/2025/5"), ("BrakID", "1"))
    zatwierdz_faktury_fa3(cfg, conn, _partia(("k.xml", xml)), kontekst=kontekst_testowy())

    wynik = zatwierdz_faktury_fa3(cfg, conn, _partia(("k.xml", xml)), kontekst=kontekst_testowy())

    assert wynik.pominiete_duplikaty == ("FV/2025/5",)
    assert len(_rejestr(conn)) == 1


def test_inny_konsument_z_tym_samym_numerem_to_nie_duplikat(srodowisko):
    """Klucz nabywcy bez NIP-u to identyfikator razem z nazwą: dwóch różnych konsumentów
    z tym samym numerem to dwie różne faktury, a nie pominięty duplikat."""
    cfg, conn = srodowisko
    pierwszy = _nabywca_bez_nip(faktura_xml("FV/2025/6"), ("BrakID", "1"))
    drugi = _nabywca_bez_nip(faktura_xml("FV/2025/6", nabywca_nazwa="Inna Osoba"), ("BrakID", "1"))

    podglad = podglad_faktur_fa3(
        cfg, conn, _partia(("p.xml", pierwszy), ("d.xml", drugi))
    )
    assert [w.stan for w in podglad.wiersze] == ["nowa", "nowa"]


def test_plik_z_obcym_sprzedawca_odmawia_w_podgladzie(srodowisko):
    cfg, conn = srodowisko
    obcy = _sprzedawca_inny(faktura_xml("FV/2025/7"))

    podglad = podglad_faktur_fa3(cfg, conn, _partia(("obcy.xml", obcy)))

    assert podglad.wiersze[0].stan == "odmowa"
    assert "to nie ta firma" in (podglad.wiersze[0].powod or "")


def test_zatwierdzenie_z_obcym_sprzedawca_nic_nie_zapisuje(srodowisko):
    cfg, conn = srodowisko
    obcy = _sprzedawca_inny(faktura_xml("FV/2025/8"))

    with pytest.raises(NieprawidloweDaneError, match="to nie ta firma"):
        zatwierdz_faktury_fa3(cfg, conn, _partia(("obcy.xml", obcy)), kontekst=kontekst_testowy())
    assert _rejestr(conn) == []
