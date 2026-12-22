"""Etykiety okna z liczbami przepisów: każda liczba idzie za rejestrem reguł.

Każdy test podmienia regułę w rejestrze i sprawdza tekst etykiety albo pozycję listy,
a nie literał w kodzie okna. Testy wymagają PySide6, więc biegną w GitHub Actions."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")

from eliczydlo.gui.dialogi_ksef import (
    _combo_odliczenia_importu,
    _kategorie_leasingu,
    _wybor_stawek_vat,
)
from eliczydlo.gui.dialogi_srodki_trwale import PrzyjmijSrodekDialog
from eliczydlo.gui.screens.cit import _brak_profilu
from eliczydlo.gui.screens.kartoteka_placowa import _kup_wybory
from eliczydlo.gui.screens.lista_plac import _DodajPozycjeDialog
from eliczydlo.gui.screens.profile_podatkowe import _formy_opodatkowania
from eliczydlo.gui.screens.vat_ue import _formularz
from eliczydlo.podatki import rejestr_regul

pytestmark = pytest.mark.gui

DZIS = date(2026, 12, 16)


def _podmien_wartosc(monkeypatch, klucz: str, wartosc: Decimal) -> None:
    nowe = tuple(replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def test_kategorie_samochodu_w_leasingu_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_A, Decimal("250000"))
    etykiety = dict(_kategorie_leasingu(DZIS))
    assert etykiety["a"] == "a — 250 000 zł (także pojazd elektryczny i wodorowy)"
    assert etykiety["b"] == "b — 150 000 zł (emisja CO2 poniżej 50 g/km)"


def test_stawki_vat_na_wyborze_z_rejestru(monkeypatch):
    assert _wybor_stawek_vat(DZIS)[1:3] == [("23", "23 %"), ("8", "8 %")]
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_STAWKA_PODSTAWOWA, Decimal("0.22"))
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_8, Decimal("0.07"))
    assert _wybor_stawek_vat(DZIS)[1:3] == [("22", "22 %"), ("7", "7 %")]


def test_brak_kartoteki_cit_podaje_stawki_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.08"))
    assert "stawką 8% czy 19%" in _brak_profilu()


def test_forma_liniowa_podaje_stawke_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.PIT_LINIOWY_STAWKA, Decimal("0.15"))
    assert _formy_opodatkowania(DZIS)[0] == ("liniowy", "Liniowy 15%")


def test_kategoria_samochodu_srodka_trwalego_z_rejestru(qtbot, monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_C, Decimal("120000"))
    okno = PrzyjmijSrodekDialog()
    qtbot.addWidget(okno)
    assert okno._kategoria.itemText(3) == (
        "lit. c: CO2 od 50 g/km, 120 000 zł (wprowadzony przed 1.01.2026: 150 000 zł)"
    )


def _etykiety(combo) -> dict:
    return {combo.itemData(i): combo.itemText(i) for i in range(combo.count())}


def test_pojazd_w_imporcie_uslug_z_rejestru(qtbot, monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, Decimal("0.3"))
    combo = _combo_odliczenia_importu()
    qtbot.addWidget(combo)
    assert _etykiety(combo)["pojazd-50"] == "pojazd 30 % (art. 86a)"


def test_stawka_5_proc_na_wyborze_z_rejestru(monkeypatch):
    assert _wybor_stawek_vat(DZIS)[3] == ("5", "5 %")
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_5, Decimal("0.03"))
    assert _wybor_stawek_vat(DZIS)[3] == ("3", "3 %")


def test_stawki_i_pojazd_w_vat_ue_z_rejestru(qtbot, monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, Decimal("0.3"))
    _podmien_wartosc(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_5, Decimal("0.03"))
    formularz = _formularz((), stawka=True, odliczenie=True)
    qtbot.addWidget(formularz.widget)
    assert [formularz.stawka.itemText(i) for i in range(formularz.stawka.count())] == ["", "23", "8", "3"]
    assert _etykiety(formularz.odliczenie)["pojazd-50"] == "pojazd 30 % (art. 86a)"


def test_kup_w_kartotece_placowej_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.KUP_PROCENT_ZLECENIA, Decimal("0.25"))
    _podmien_wartosc(monkeypatch, rejestr_regul.KUP_PROCENT_TWORCA, Decimal("0.4"))
    etykiety = dict(_kup_wybory(DZIS))
    assert etykiety["procent20"] == "25% (zlecenie, dzieło)"
    assert etykiety["tworca"] == "40% z praw autorskich (twórca)"


def test_samochod_na_liscie_plac_z_rejestru(qtbot, monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_PRYWATNY_DO_60KW, Decimal("300.00"))
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_PRYWATNY_POZOSTALE, Decimal("500.00"))
    okno = _DodajPozycjeDialog(())
    qtbot.addWidget(okno)
    etykiety = _etykiety(okno._samochod)
    assert etykiety["do_60kw"] == "do 60 kW (300 zł miesięcznie)"
    assert etykiety["powyzej_60kw"] == "powyżej 60 kW (500 zł miesięcznie)"
    assert etykiety["elektryczny"] == "elektryczny albo wodorowy (300 zł)"
