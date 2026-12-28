"""Model listy faktur sprzedaży: kolumna „Brutto” pokazuje walutę faktury, a faktura w złotych zostaje bez kodu.

Dane fikcyjne: faktura na 20 000,00 EUR (waluta obca) i na 1 000,00 zł (PLN). Przed poprawką komórka EUR
wyglądała jak złotówkowa.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core.kwoty import formatuj_kwote  # noqa: E402
from eliczydlo.faktury.widok import WierszFaktury  # noqa: E402
from eliczydlo.gui.model_faktur import ModelFaktur  # noqa: E402

_KOLUMNA_BRUTTO = 4


def _wiersz(waluta: str, brutto: str) -> WierszFaktury:
    return WierszFaktury(
        id=1,
        numer="FV/1/2026",
        data_wystawienia="2026-08-20",
        nabywca_nazwa="Gmina Testowa",
        nabywca_nip="1111111111",
        brutto=Decimal(brutto),
        status="przyjeta",
        status_opis="przyjęta",
        nr_ksef=None,
        sciezka_pdf=None,
        waluta=waluta,
    )


def test_brutto_faktury_walutowej_niesie_kod_waluty():
    model = ModelFaktur((_wiersz("EUR", "20000.00"),))

    wartosc = model.data(model.index(0, _KOLUMNA_BRUTTO))

    assert wartosc == f"{formatuj_kwote(Decimal('20000.00'))} EUR"


def test_brutto_faktury_w_zlotych_nie_dostaje_kodu_waluty():
    model = ModelFaktur((_wiersz("PLN", "1000.00"),))

    wartosc = model.data(model.index(0, _KOLUMNA_BRUTTO))

    assert wartosc == formatuj_kwote(Decimal("1000.00"))
    assert "PLN" not in wartosc


_KOLUMNA_KSIEGI = 7


@pytest.mark.parametrize("status", ["robocza", "odrzucona"])
def test_faktura_nie_wyslana_nie_ma_w_ksiegach_slowa_komplet(status):
    """Faktura przerwana albo odrzucona nie weszła do ksiąg, więc kolumna Księgi pokazuje myślnik.
    Na starym kodzie każda faktura bez braków dostawała „komplet”, więc ta asercja padała."""
    wiersz = replace(_wiersz("PLN", "1000.00"), status=status, status_opis="przerwana")
    model = ModelFaktur((wiersz,))

    assert model.data(model.index(0, _KOLUMNA_KSIEGI)) == "—"


def test_faktura_wyslana_bez_brakow_ma_w_ksiegach_komplet():
    wiersz = replace(_wiersz("PLN", "1000.00"), status="wyslana", status_opis="wysłana")
    model = ModelFaktur((wiersz,))

    assert model.data(model.index(0, _KOLUMNA_KSIEGI)) == "komplet"
