"""Ewidencja i deklaracja JPK_V7M dla sprzedaży zagranicznej (np I, np II, WDT, eksport).

Przy np II K_12 jest pozycją „w tym” względem K_11 (art. 100 ust. 1 pkt 4):
wiersz z np II niesie tę samą kwotę w obu kolumnach, a P_37 sumuje ją raz,
bo sumuje K_11, a nie K_12. Wnioskowane z XSD (P_37 pomija P_12), nie z
objaśnień MF, których w repo nie ma.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from lxml import etree

from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.rejestr_vat import model as rv_model


def _wiersz(kwoty: dict[str, Decimal]) -> jpk_dane.WierszSprzedazy:
    return jpk_dane.WierszSprzedazy(
        lp=1,
        nr_kontrahenta="123456789",
        nazwa_kontrahenta="Muster GmbH",
        dowod_sprzedazy="FV/2026/1",
        data_wystawienia="2026-08-25",
        data_sprzedazy="2026-08-25",
        nr_ksef=None,
        typ_dokumentu=None,
        gtu=(),
        tp=False,
        kwoty=kwoty,
        znacznik="BFK",
    )


def _dane(*wiersze: jpk_dane.WierszSprzedazy) -> jpk_dane.DaneOkresuJPK:
    return jpk_dane.DaneOkresuJPK(
        okres="2026-08",
        sprzedaz=tuple(wiersze),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
    )


def _pola_deklaracji(dane: jpk_dane.DaneOkresuJPK) -> dict[str, str]:
    root = etree.Element("Root")
    v7m._deklaracja(root, dane)
    return {e.tag: e.text or "" for e in root.iter() if e.tag.startswith("P_")}


def test_mapowanie_stawek_zagranicznych_na_kolumny_rejestru():
    assert rv_model._KOLUMNY_STAWKI["np I"] == (("k_11",), None)
    assert rv_model._KOLUMNY_STAWKI["np II"] == (("k_11", "k_12"), None)
    assert rv_model._KOLUMNY_STAWKI["0 WDT"] == (("k_21",), None)
    assert rv_model._KOLUMNY_STAWKI["0 EX"] == (("k_22",), None)


def test_np_ii_w_obu_kolumnach_k11_i_k12_sumuje_sie_raz():
    dane = _dane(_wiersz({"k_11": Decimal("1000.00"), "k_12": Decimal("1000.00")}))

    assert dane.k_11 == Decimal("1000.00")
    assert dane.k_12 == Decimal("1000.00")
    assert dane.p_37_suma_podstaw == Decimal("1000")


def test_np_i_wpisuje_sie_tylko_w_k11():
    dane = _dane(_wiersz({"k_11": Decimal("500.00")}))

    assert dane.k_12 == Decimal("0")
    assert dane.p_37_suma_podstaw == Decimal("500")


def test_deklaracja_ma_p11_i_p12_dla_np_ii():
    pola = _pola_deklaracji(_dane(_wiersz({"k_11": Decimal("1000.00"), "k_12": Decimal("1000.00")})))

    assert pola["P_11"] == "1000"
    assert pola["P_12"] == "1000"
    assert pola["P_37"] == "1000"
    assert "P_13" not in pola


def test_deklaracja_bez_np_ii_nie_ma_p12():
    pola = _pola_deklaracji(_dane(_wiersz({"k_11": Decimal("500.00")})))

    assert pola["P_11"] == "500"
    assert "P_12" not in pola


def test_wdt_i_eksport_ida_do_p21_i_p22():
    dane = _dane(
        _wiersz({"k_21": Decimal("4250.00")}),
        _wiersz({"k_22": Decimal("800.00")}),
    )
    pola = _pola_deklaracji(dane)

    assert pola["P_21"] == "4250"
    assert pola["P_22"] == "800"
    assert pola["P_37"] == "5050"


def test_nabywca_z_vat_ue_ma_kod_kraju_nadania_tin_przed_nrkontrahenta():
    # XSD SprzedazWiersz: KodKrajuNadaniaTIN (opcjonalny) idzie przed NrKontrahenta,
    # a NrKontrahenta to sam numer bez prefiksu kraju.
    parent = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(parent, replace(_wiersz({"k_21": Decimal("4250.00")}), kod_kraju_tin="DE"))
    wiersz = parent.find("SprzedazWiersz")
    assert wiersz is not None
    kolejnosc = [e.tag for e in wiersz]
    assert kolejnosc.index("KodKrajuNadaniaTIN") + 1 == kolejnosc.index("NrKontrahenta")
    assert wiersz.find("KodKrajuNadaniaTIN").text == "DE"
    assert wiersz.find("NrKontrahenta").text == "123456789"


def test_kod_kraju_tin_sprzedazy_tylko_dla_numeru_vat_ue():
    # Grecja: prefiks VAT UE to EL, bo schema wyklucza kod GR w KodKrajuNadaniaTIN.
    assert jpk_dane._kod_kraju_tin_sprzedaz("vat_ue", "DE") == "DE"
    assert jpk_dane._kod_kraju_tin_sprzedaz("vat_ue", "GR") == "EL"
    assert jpk_dane._kod_kraju_tin_sprzedaz("nr_id", "US") is None
    assert jpk_dane._kod_kraju_tin_sprzedaz("nip", "PL") is None


def test_ewidencja_wiersza_ma_k11_k12_k21_w_kolejnosci_schemy():
    parent = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(
        parent,
        _wiersz(
            {
                "k_11": Decimal("1000.00"),
                "k_12": Decimal("1000.00"),
                "k_21": Decimal("4250.00"),
            }
        ),
    )
    wiersz = parent.find("SprzedazWiersz")
    assert wiersz is not None
    kolumny = [e.tag for e in wiersz if e.tag.startswith("K_")]

    assert kolumny == ["K_11", "K_12", "K_21"]
