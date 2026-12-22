"""Ekran Kontrahenci, „Do zapłaty”: tytuł przelewu za kilka faktur jednego dostawcy (art. 108g ustawy o VAT).

Okno nie składa tytułu, tylko pokazuje to, co zwraca `uslugi.kontrahenci.do_zaplaty`. Test woła prawdziwą
metodę `_ustaw_do_zaplaty` na obiekcie-atrapie z prawdziwymi kontrolkami Qt i sprawdza tekst etykiety:
jeden wiersz na dostawcę, a faktury jednej faktury nie dostają tytułu zbiorczego."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QLabel, QTableWidget

from eliczydlo.bank.dopasowanie import Obowiazek108g
from eliczydlo.bank.przelew_zbiorczy import TytulZbiorczy
from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci
from eliczydlo.uslugi.kontrahenci import FakturaDoSprawdzenia, PlatnoscDoZaplaty


def _platnosc(numer: str, nr_ksef: str, zbiorczy: TytulZbiorczy | None) -> PlatnoscDoZaplaty:
    faktura = FakturaDoSprawdzenia(
        faktura_zakupu_id=1,
        waluta="PLN",
        numer_faktury=numer,
        sprzedawca_nip="1111111111",
        sprzedawca_nazwa="Dostawca testowy",
        brutto=Decimal("24600.00"),
        data_wystawienia="2027-03-02",
        brutto_pln=Decimal("24600.00"),
        nr_ksef=nr_ksef,
    )
    return PlatnoscDoZaplaty(
        faktura=faktura,
        tytul_przelewu=f"Za fakturę {numer}; nr KSeF {nr_ksef}",
        komunikat_mpp=None,
        obowiazek_108g=Obowiazek108g(stan="tak", powod="nabywca i dostawca są czynnymi podatnikami VAT"),
        przelew_zbiorczy=zbiorczy,
    )


@pytest.fixture
def okno(qtbot):
    atrapa = SimpleNamespace(
        _platnosci_do_zaplaty=[],
        _pozycje_do_zaplaty=[],
        _werdykt_kosztu=QLabel(),
        _werdykt_do_zaplaty=QLabel(),
        _tabela_do_zaplaty=QTableWidget(0, 7),
        _etykieta_zbiorcze=QLabel(),
    )
    for widzet in (atrapa._werdykt_kosztu, atrapa._werdykt_do_zaplaty, atrapa._tabela_do_zaplaty, atrapa._etykieta_zbiorcze):
        qtbot.addWidget(widzet)
    return atrapa


def test_etykieta_pokazuje_tytul_zbiorczy_raz_na_dostawce(okno):
    zbiorczy = TytulZbiorczy(
        tytul="Za faktury KSeF: KSEF-A; KSEF-B",
        identyfikator=None,
        zdanie="Identyfikatora zbiorczego dla tych faktur nie ma w bazie.",
    )
    pozycje = [_platnosc("FV/A", "KSEF-A", zbiorczy), _platnosc("FV/B", "KSEF-B", zbiorczy)]

    EkranKontrahenci._ustaw_do_zaplaty(okno, pozycje)

    tekst = okno._etykieta_zbiorcze.text()
    assert tekst.count("Przelew za wszystkie faktury z listy od dostawcy NIP 1111111111") == 1
    assert "Za faktury KSeF: KSEF-A; KSEF-B" in tekst
    assert "Identyfikatora zbiorczego dla tych faktur nie ma w bazie." in tekst


def test_pojedyncza_faktura_nie_dostaje_etykiety_zbiorczej(okno):
    EkranKontrahenci._ustaw_do_zaplaty(okno, [_platnosc("FV/A", "KSEF-A", None)])

    assert okno._etykieta_zbiorcze.text() == ""
