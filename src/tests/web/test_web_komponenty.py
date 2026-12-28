"""Składniki widoku wspólne dla ekranów: plakietki i zakładki miesięcy."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from eliczydlo.web.komponenty import (
    miesiac_z_zapytania,
    plakietka,
    plakietka_ksiegowania,
    plakietka_statusu_sprzedazy,
    w_miesiacu,
    zakladki_miesiecy,
)
from tests.web.narzedzia_html import tekst_widoczny


def test_plakietka_zachowuje_tekst_opisu_i_escapuje_go():
    html = str(plakietka("ok", "wysłana <b>"))
    assert 'class="plakietka plakietka-ok"' in html and "&lt;b&gt;" in html
    assert tekst_widoczny(str(plakietka_statusu_sprzedazy("przyjeta", "przyjęta"))) == "przyjęta"
    assert "plakietka-neutralny" in str(plakietka("nieznany-rodzaj", "x"))


def test_plakietka_ksiegowania_ma_ten_sam_tekst_co_okno():
    assert tekst_widoczny(str(plakietka_ksiegowania("", "wyslana"))) == "komplet"
    assert tekst_widoczny(str(plakietka_ksiegowania("rejestr VAT", "wyslana"))) == "BRAK: rejestr VAT"
    assert tekst_widoczny(str(plakietka_ksiegowania("", "robocza"))) == "—"
    assert tekst_widoczny(str(plakietka_ksiegowania("", "odrzucona"))) == "—"


def test_miesiac_z_zapytania_przyjmuje_tylko_01_do_12():
    assert miesiac_z_zapytania(None) is None and miesiac_z_zapytania("") is None
    assert miesiac_z_zapytania("09") == "09"
    for zly in ("13", "00", "9", "ab", "2026-09"):
        with pytest.raises(HTTPException) as blad:
            miesiac_z_zapytania(zly)
        assert blad.value.status_code == 400


def test_zakladki_miesiecy_licza_dokumenty_i_oznaczaja_wybrany():
    daty = ["2026-09-30", "2026-09-01", "2026-10-02", None]
    zakladki = zakladki_miesiecy(daty, "/faktury-sprzedaz", "2026", "10")
    assert [(z["etykieta"], z["licznik"], z["aktywna"]) for z in zakladki] == [
        ("Wszystkie", "4", False),
        ("Wrzesień", "2", False),
        ("Październik", "1", True),
    ]
    assert zakladki[2]["adres"] == "/faktury-sprzedaz?rok=2026&miesiac=10"
    # wybrany miesiąc bez dokumentów też ma zakładkę
    assert ("Styczeń", "0") in [(z["etykieta"], z["licznik"]) for z in zakladki_miesiecy(daty, "/x", "2026", "01")]


def test_w_miesiacu_filtruje_po_dacie_iso():
    assert w_miesiacu("2026-09-30", None) and w_miesiacu("2026-09-30", "09")
    assert not w_miesiacu("2026-09-30", "10") and not w_miesiacu(None, "09")
