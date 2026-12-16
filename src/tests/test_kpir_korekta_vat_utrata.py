"""Korekta kosztu o VAT po utracie zwolnienia z VAT (art. 113 ust. 5 ustawy o VAT,
objaśnienie 15 do rozporządzenia o KPiR, Dz.U. 2025 poz. 1299).

Scenariusz z `test_vat_utrata_cd`: utrata zwolnienia w sierpniu 2026. Zakup Z0
z marca 2026 (netto 500,00 zł, VAT 115,00 zł) jest ustalony jako związany ze
sprzedażą opodatkowaną, więc jego VAT idzie do P_48 sierpnia (art. 91 ust. 7d VAT).
Ten VAT był kosztem w KPiR, więc koszt trzeba skorygować.

Oczekiwane wartości policzone ręcznie:
- VAT do korekty: 115,00 zł (Z0),
- wpis w miesiącu po utracie, czyli we wrześniu 2026,
- wrzesień bez kosztów: redukcja 0,00 zł, przychód 115,00 zł,
- wrzesień z zakupem netto 100,00 zł: redukcja 100,00 zł (koszt nie schodzi poniżej
  zera), przychód 115,00 − 100,00 = 15,00 zł,
- drugi wpis za ten sam miesiąc odmawia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from tests.conftest import kontekst_testowy
from tests.test_vat_utrata_cd import _scenariusz_utraty, _zakup, cfg_conn  # noqa: F401 (fixture)


@pytest.fixture
def scenariusz(cfg_conn):
    cfg, conn = cfg_conn
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _scenariusz_utraty(conn)
    return cfg, conn


def _wpisy_korekty(conn, miesiac: str):
    return conn.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE miesiac = ? AND zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT%'",
        (miesiac,),
    ).fetchall()


def test_wyzwalacz_liczy_vat_z_decyzji_w_miesiacu_utraty(scenariusz):
    cfg, conn = scenariusz
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))

    korekta = uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=2026)

    assert korekta is not None
    assert korekta.miesiac_utraty == "2026-08"
    assert korekta.kwota == Decimal("115.00")
    assert korekta.faktury == (z0,)


def test_bez_decyzji_nie_ma_korekty(scenariusz):
    cfg, conn = scenariusz
    _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    assert uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=2026) is None


def test_korekta_bez_kosztow_w_miesiacu_daje_caly_vat_jako_przychod(scenariusz):
    cfg, conn = scenariusz
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))

    wynik = uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )

    assert wynik.miesiac == "2026-09"
    assert wynik.kwota_vat == Decimal("115.00")
    assert wynik.redukcja == Decimal("0.00")
    assert wynik.przychod == Decimal("115.00")
    wpisy = _wpisy_korekty(conn, "2026-09")
    assert len(wpisy) == 1
    przychod, koszt = (Decimal(x) for x in wpisy[0])
    assert przychod == Decimal("115.00")
    assert koszt == Decimal("0")


def test_korekta_zmniejsza_koszty_miesiaca_do_zera_a_nadwyzke_daje_do_przychodu(scenariusz):
    cfg, conn = scenariusz
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    z4 = _zakup(conn, numer="F/Z4", wplyw="2026-09-05", netto="100.00", vat="23.00")
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        z4,
        kontekst=kontekst_testowy("zakup wrześniowy"),
        miesiac="2026-09",
        kolumna_kosztu="15",
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )

    wynik = uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )

    assert wynik.redukcja == Decimal("100.00")
    assert wynik.przychod == Decimal("15.00")
    przychod, koszt = (Decimal(x) for x in _wpisy_korekty(conn, "2026-09")[0])
    assert koszt == Decimal("-100.00")
    assert przychod == Decimal("15.00")


def test_drugi_wpis_korekty_za_ten_miesiac_odmawia(scenariusz):
    cfg, conn = scenariusz
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
            cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
        )

    assert blad.value.kod == "kpir.korekta_vat_juz_zaksiegowana"
    assert len(_wpisy_korekty(conn, "2026-09")) == 1


def test_bez_decyzji_korekta_odmawia_bez_wpisu(scenariusz):
    cfg, conn = scenariusz
    _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
            cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
        )

    assert blad.value.kod == "kpir.brak_vat_do_korekty"
    assert _wpisy_korekty(conn, "2026-09") == []
