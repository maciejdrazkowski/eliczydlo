"""Testy obowiązkowego MPP (naprawa defektu:
`fa3.py` miał `P_18A` na sztywno "2"). Art. 106e ust. 1 pkt 18a ustawy
o VAT: P_18A="1" gdy jakakolwiek pozycja faktury jest z załącznika nr 15
do ustawy ORAZ wartość BRUTTO CAŁEJ faktury przekracza
`PROG_MPP_OBOWIAZKOWY_BRUTTO` (15 000 zł) — próg dotyczy sumy brutto
całej faktury ("kwota należności ogółem"), nie samych pozycji z
załącznika 15 (zweryfikowane wprost w dokumentacji elementu P_18A schemy
FA(3))."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from reportlab.pdfgen import canvas as reportlab_canvas

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    Podmiot,
    PozycjaFaktury,
    podsumuj_pozycje,
)
from eliczydlo.faktury.wizualizacja import generuj_pdf
from eliczydlo.podatki import rejestr_regul
from tests.conftest import REPO_ROOT, XSD_DIR

_XSD_SCIEZKA = XSD_DIR / "schemat_FA(3)_v1-0E.xsd"

#: Próg MPP z rejestru reguł na datę wystawienia z testów (art. 108a ust. 1a ustawy o VAT).
PROG_MPP_OBOWIAZKOWY_BRUTTO = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, date(2026, 8, 25))

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


def _faktura(cena_netto: Decimal, zalacznik_15: bool) -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Laptop",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=cena_netto,
                stawka_vat="23",
                zalacznik_15=zalacznik_15,
            ),
        ),
    )


def test_zalacznik_15_ponizej_progu_p18a_nie(walidator):
    # netto 10000 * 1.23 = 12300.00 brutto < 15000 -> P_18A = "2" mimo
    # załącznika 15.
    dane = _faktura(Decimal("10000.00"), zalacznik_15=True)
    assert dane.brutto < PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert dane.czy_mpp_obowiazkowy is False

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    assert walidator.waliduj(xml).ok is True
    assert b"<P_18A>2</P_18A>" in xml


def test_zalacznik_15_powyzej_progu_p18a_tak(walidator):
    # netto 20000 * 1.23 = 24600.00 brutto > 15000, pozycja z załącznika 15
    # -> P_18A = "1".
    dane = _faktura(Decimal("20000.00"), zalacznik_15=True)
    assert dane.brutto > PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert dane.czy_mpp_obowiazkowy is True

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    assert walidator.waliduj(xml).ok is True
    assert b"<P_18A>1</P_18A>" in xml


def test_powyzej_progu_bez_zalacznika_15_p18a_nie(walidator):
    # Ta sama kwota wysoka, ale ŻADNA pozycja nie jest z załącznika 15
    # -> P_18A pozostaje "2" mimo przekroczenia progu kwotowego.
    dane = _faktura(Decimal("20000.00"), zalacznik_15=False)
    assert dane.brutto > PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert dane.czy_mpp_obowiazkowy is False

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    assert walidator.waliduj(xml).ok is True
    assert b"<P_18A>2</P_18A>" in xml


def test_brutto_dokladnie_na_progu_nie_przekracza(walidator):
    # "Przekracza kwotę 15 000 zł" — próg wyłączny. netto 12195.12 *
    # 1.23 = 14999.9976 -> zaokrąglone 15000.00 dokładnie, NIE przekracza.
    dane = _faktura(Decimal("12195.12"), zalacznik_15=True)
    assert dane.brutto == PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert dane.czy_mpp_obowiazkowy is False


def test_adnotacja_mpp_w_pdf_gdy_obowiazkowy(tmp_path, monkeypatch):
    teksty: list[str] = []
    oryginalny = reportlab_canvas.Canvas.drawString

    def _przechwyc(self, x, y, tekst, *a, **kw):
        teksty.append(tekst)
        return oryginalny(self, x, y, tekst, *a, **kw)

    monkeypatch.setattr(reportlab_canvas.Canvas, "drawString", _przechwyc)

    dane = _faktura(Decimal("20000.00"), zalacznik_15=True)
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    generuj_pdf(
        dane, xml, srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "f.pdf"
    )

    assert "mechanizm podzielonej płatności" in teksty


def test_brak_adnotacji_mpp_w_pdf_gdy_nieobowiazkowy(tmp_path, monkeypatch):
    teksty: list[str] = []
    oryginalny = reportlab_canvas.Canvas.drawString

    def _przechwyc(self, x, y, tekst, *a, **kw):
        teksty.append(tekst)
        return oryginalny(self, x, y, tekst, *a, **kw)

    monkeypatch.setattr(reportlab_canvas.Canvas, "drawString", _przechwyc)

    dane = _faktura(Decimal("10000.00"), zalacznik_15=True)
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    generuj_pdf(
        dane, xml, srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "f.pdf"
    )

    assert "mechanizm podzielonej płatności" not in teksty


def test_konsument_bez_id_z_zalacznikiem_15_nie_dostaje_obowiazkowego_mpp(walidator):
    # netto 20000.00 + VAT 23% 4600.00 = brutto 24600.00 > 15000 i pozycja z załącznika 15, ale nabywca to
    # konsument bez identyfikatora (brak_id), a MPP dotyczy dostawy na rzecz podatnika -> P_18A = "2".
    konsument = Podmiot(
        nip="", nazwa="Anna Nowak", adres_l1="ul. Lipowa 2", adres_l2="00-002 Kraków", rodzaj_id="brak_id"
    )
    dane = DaneFaktury(
        numer="FV/2026/2",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=konsument,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Laptop",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="23",
                zalacznik_15=True,
            ),
        ),
    )
    assert dane.brutto == Decimal("24600.00")
    assert dane.czy_mpp_obowiazkowy is False

    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    assert walidator.waliduj(xml).ok is True
    assert b"<P_18A>2</P_18A>" in xml


def test_podglad_sum_konsumenta_bez_obowiazkowego_mpp():
    # Podgląd przed wysyłką ma ten sam wynik P_18A co XML: dla tej samej pozycji zależy tylko od nabywcy.
    pozycja = PozycjaFaktury(
        nazwa="Laptop",
        ilosc=Decimal("1"),
        jm="szt",
        cena_netto=Decimal("20000.00"),
        stawka_vat="23",
        zalacznik_15=True,
    )
    assert podsumuj_pozycje((pozycja,), date(2026, 8, 25)).mpp_obowiazkowy is True
    assert podsumuj_pozycje((pozycja,), date(2026, 8, 25), nabywca_bez_id=True).mpp_obowiazkowy is False
