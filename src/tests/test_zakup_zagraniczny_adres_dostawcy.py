"""Adres dostawcy spoza Polski z faktury zakupu idzie do JPK_PKPiR (K_5B), a kol. 5 KPiR niesie kod
kraju dostawcy. Dane fikcyjne: dostawca z USA z numerem bez prefiksu (same cyfry), jak w uwadze
recenzji. Kwoty nie są tu przedmiotem testu; kol. 5 i K_4A/K_4B wynikają z ręcznych wartości poniżej.
"""

from __future__ import annotations

import sqlite3

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.jpk import pkpir as jpk_pkpir
from eliczydlo.uslugi import zakupy_zagraniczne
from tests.stare_fikstury import kontekst_testowy, oznacz_profil_vat
from tests.test_zakupy_zagraniczne import cfg, conn  # noqa: F401 (fixtury tego modułu)


def _zakup_z_usa(cfg, conn, **zmiany):
    dane = dict(
        kontekst=kontekst_testowy("zakup z USA"),
        numer_faktury="US-0001",
        nazwa_dostawcy="Dostawca Gamma, Inc",
        kraj_dostawcy="US",
        nr_vat_dostawcy="123456789",
        adres_dostawcy="Gamma Street 1, Austin TX",
        data_wystawienia="2026-10-31",
        data_wykonania="2026-10-31",
        data_zaplaty="2026-10-31",
        waluta="USD",
        kwota_netto="10.00",
        kurs_nbp="3.9251",
        tabela_nbp="212/A/NBP/2026",
        kurs_vat="3.9251",
        tabela_vat="212/A/NBP/2026",
        odliczenie="pelne",
        potwierdzam_art_28b=True,
        stawka_vat="23",
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, **dane)


def test_zakup_z_usa_bez_prefiksu_ma_kod_kraju_w_kol5_i_adres_w_jpk(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    _zakup_z_usa(cfg, conn)

    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis ORDER BY id DESC LIMIT 1").fetchone()
    # Numer `123456789` dostaje kod kraju US, nie czyta się z niego kodu z dwóch pierwszych cyfr.
    assert wpis["kol5_id_podatkowy_kraj"] == "US123456789"

    wiersz = jpk_pkpir._wiersz_pkpir(conn, cfg, wpis)
    korzen = etree.Element("PKPIR")
    jpk_pkpir._wiersz(korzen, wiersz)
    element = korzen.find("PKPIRWiersz")
    assert element is not None
    assert element.findtext("K_4A") == "US"
    assert element.findtext("K_4B") == "123456789"
    assert element.findtext("K_5A") == "Dostawca Gamma, Inc"
    assert element.findtext("K_5B") == "Gamma Street 1, Austin TX"


def test_zakup_z_zagranicy_bez_adresu_to_odmowa_bez_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zakup_z_usa(cfg, conn, adres_dostawcy="   ")
    assert blad.value.kod == "zakup_zagraniczny.brak_adresu_dostawcy"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
