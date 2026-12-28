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
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from tests.conftest import kontekst_testowy
from tests.test_vat_utrata_cd import _sprzedaz, _scenariusz_utraty, _zakup, cfg_conn  # noqa: F401 (fixture)


@pytest.fixture
def scenariusz(cfg_conn):
    cfg, conn = cfg_conn
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _scenariusz_utraty(conn)
    return cfg, conn


def _zaksieguj_zakup_zwolniony(
    cfg, conn, *, numer: str, wplyw: str, netto: str, vat: str, odliczenie: str | None = None
) -> int:
    """Zakup z okresu zwolnienia księgowany usługą KPiR, tak jak robi to właściciel. Prawo
    bierze się z przepisu (bez `odliczenie`) albo z jawnego wyboru, a rejestr wpisuje usługa."""
    faktura_id = _zakup(conn, numer=numer, wplyw=wplyw, netto=netto, vat=vat, w_rejestrze=False)
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(f"zakup {numer}"),
        miesiac=wplyw[:7],
        kolumna_kosztu="15",
        odliczenie=odliczenie,
    )
    return faktura_id


def _wpisy_korekty(conn, miesiac: str):
    return conn.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE miesiac = ? AND zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT%'",
        (miesiac,),
    ).fetchall()


def test_wyzwalacz_liczy_vat_z_decyzji_w_miesiacu_utraty(scenariusz):
    cfg, conn = scenariusz
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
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
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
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
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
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
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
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


def test_utrata_cofnieta_o_miesiac_nie_podwaja_korekty(scenariusz):
    """Korekta za sierpień jest już we wrześniu (Z0 115,00 zł). Sprzedaż z 15.07.2026 na 240 001,00 zł netto
    przesuwa utratę na lipiec, więc korekta liczy się za sierpień. Program odmawia kodem
    `kpir.korekta_vat_juz_zaksiegowana` z Lp. istniejącego wpisu i nie dopisuje drugiego: w sierpniu zero wpisów,
    we wrześniu nadal jeden."""
    cfg, conn = scenariusz
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )
    assert len(_wpisy_korekty(conn, "2026-09")) == 1

    _sprzedaz(conn, numer="FV/2026/0", data="2026-07-15", stawka="23", netto="240001.00", vat="55200.23")
    korekta = uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=2026)
    assert korekta.miesiac_utraty == "2026-07"

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
            cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
        )

    assert blad.value.kod == "kpir.korekta_vat_juz_zaksiegowana"
    assert "Lp." in str(blad.value)
    # Komunikat ma pokazać, co porównać: miesiąc wpisu, nowy miesiąc utraty i wyliczoną kwotę po cofnięciu.
    assert "jest już w KPiR za 2026-09" in str(blad.value)
    assert "Utrata wypada teraz w 2026-07" in str(blad.value)
    assert formatuj_kwote(korekta.kwota) in str(blad.value)
    assert _wpisy_korekty(conn, "2026-08") == []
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


def test_zakup_zwolnionego_domyslnie_idzie_brutto_do_kosztu_i_po_decyzji_wraca_do_p48(scenariusz):
    """Przypadek z werdyktu C207#1 przez pełną ścieżkę księgowania, liczby ręcznie. Zakup z marca,
    netto 500,00 zł + VAT 115,00 zł, bez jawnego wyboru: firma zwolniona nie odlicza, więc kol. 15 =
    615,00 zł. Utrata 05.08, decyzja o związku, korekta we wrześniu: przychód 115,00 zł, redukcja
    0,00 zł, netto zakupu w koszcie zostaje 500,00 zł. P_48 sierpnia: Z2 460,00 + Z3 230,00 z
    `_scenariusz_utraty` oraz Z0 115,00 = 805,00 zł."""
    cfg, conn = scenariusz
    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")

    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (z0,)
    ).fetchone()[0]
    assert prawo == "brak"
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (z0,),
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("615.00")

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    wynik = uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )

    assert wynik.miesiac == "2026-09"
    assert wynik.kwota_vat == Decimal("115.00")
    assert wynik.redukcja == Decimal("0.00")
    assert wynik.przychod == Decimal("115.00")
    przychod, koszt = (Decimal(x) for x in _wpisy_korekty(conn, "2026-09")[0])
    assert (przychod, koszt) == (Decimal("115.00"), Decimal("0"))

    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-08")
    assert jpk_dane.zbierz(conn, "2026-08", korekty=korekty).p_48_podatek_naliczony == Decimal("805")


def test_zakup_zwolnionego_z_jawnym_pelne_zostaje_poza_kosztem_i_korekty_nie_ma(scenariusz):
    """Wyjątek, którego nie wolno zablokować: zakup z okresu zwolnienia, którego prawo powstanie po
    utracie, wybrany jawnie jako `pelne`. Jego VAT nie wszedł do kosztu, więc korekta kosztu ma kwotę
    zero i odmawia, a P_48 sierpnia bierze VAT: 460,00 + 230,00 + 115,00 = 805,00 zł."""
    cfg, conn = scenariusz
    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))
    z0 = _zaksieguj_zakup_zwolniony(
        cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00", odliczenie="pelne"
    )
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (z0,),
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("500.00")

    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    korekta = uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=2026)
    assert korekta is not None
    assert korekta.kwota == Decimal("0.00")

    with pytest.raises(NieprawidloweDaneError):
        uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
            cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
        )
    assert _wpisy_korekty(conn, "2026-09") == []

    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-08")
    assert jpk_dane.zbierz(conn, "2026-08", korekty=korekty).p_48_podatek_naliczony == Decimal("805")


def test_prawo_z_przepisu_rozstrzyga_dzien_utraty(scenariusz):
    cfg, conn = scenariusz
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, date(2026, 3, 10)) == "brak"
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, date(2026, 8, 4)) == "brak"
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, date(2026, 8, 5)) == "pelne"
    assert uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, date(2026, 9, 5)) == "pelne"


def test_zakup_z_miesiaca_utraty_ksiegowany_bez_wyboru_wchodzi_do_p48_i_korekty(cfg_conn):
    """Liczby ręcznie. Sprzedaż jak w `_scenariusz_utraty`, bez Z1 w rejestrze; utrata 05.08.2026.
    Z1 (wpływ 03.08, netto 4 000,00 + VAT 920,00) księgowany usługą KPiR bez wyboru: firma zwolniona,
    więc prawo `brak`, kol. 15 = 4 920,00. Decyzja o związku: P_48 sierpnia = 920 + 460 + 230 = 1 610,00
    (Z2 i Z3 bez decyzji, bo ich wpływ jest po utracie). Korekta we wrześniu: 920,00 zabiera koszt,
    przychód 920,00, redukcja 0,00."""
    cfg, conn = cfg_conn
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    z1 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00")
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")
    _zakup(conn, numer="F/Z3", wplyw="2026-08-10", netto="1000.00", vat="230.00")

    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (z1,)
    ).fetchone()[0]
    assert prawo == "brak"
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (z1,),
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("4920.00")

    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("zakup z sierpnia"))
    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-08")
    assert jpk_dane.zbierz(conn, "2026-08", korekty=korekty).p_48_podatek_naliczony == Decimal("1610")

    wynik = uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )
    assert wynik.miesiac == "2026-09"
    assert wynik.kwota_vat == Decimal("920.00")
    assert wynik.redukcja == Decimal("0.00")
    assert wynik.przychod == Decimal("920.00")
    przychod, koszt = (Decimal(x) for x in _wpisy_korekty(conn, "2026-09")[0])
    assert (przychod, koszt) == (Decimal("920.00"), Decimal("0"))


def test_zakup_z_miesiaca_utraty_z_wyborem_pelne_nie_wchodzi_do_p48_po_decyzji(cfg_conn):
    """Ten sam zakup Z1, ale jawnie `pelne`: jego VAT nie był w koszcie, więc P_48 i korekta nie zmieniają
    się przez decyzję (ta sama zasada, co dla zakupów z innych miesięcy: rejestr niesie kwoty)."""
    cfg, conn = cfg_conn
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _sprzedaz(conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True)
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    z1 = _zaksieguj_zakup_zwolniony(
        cfg, conn, numer="F/Z1", wplyw="2026-08-03", netto="4000.00", vat="920.00", odliczenie="pelne"
    )
    _zakup(conn, numer="F/Z2", wplyw="2026-08-05", netto="2000.00", vat="460.00")
    _zakup(conn, numer="F/Z3", wplyw="2026-08-10", netto="1000.00", vat="230.00")

    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z1, kontekst=kontekst_testowy("zakup z sierpnia"))
    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, "2026-08")
    assert korekty.dopisane == frozenset()
    assert uslugi_zwolnienie_vat.korekta_kosztow_vat(cfg, conn, rok=2026) is None
    assert jpk_dane.zbierz(conn, "2026-08", korekty=korekty).p_48_podatek_naliczony == Decimal("1610")


def test_decyzja_po_zaksiegowaniu_korekty_odmawia_w_obu_kierunkach(scenariusz):
    """Z0 (VAT 115,00 zł, marzec) ustalony, korekta kosztu za wrzesień już zaksięgowana. Drugi zakup z marca
    Z2 (VAT 230,00 zł): ustalenie o 230,00 zł zmieniłoby P_48 bez korekty kosztu, więc odmowa przed zmianą.
    Cofnięcie Z0 też odmawia, a wpis korekty zostaje jeden."""
    cfg, conn = scenariusz
    z0 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("korekta VAT"), rok=2026
    )
    z2 = _zaksieguj_zakup_zwolniony(cfg, conn, numer="F/Z2", wplyw="2026-03-20", netto="1000.00", vat="230.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z2, kontekst=kontekst_testowy("zakup z marca"))
    assert blad.value.kod == "zwiazek.korekta_juz_zaksiegowana"
    assert conn.execute("SELECT COUNT(*) FROM zakup_zwiazany_ze_sprzedaza WHERE faktura_zakupu_id = ?", (z2,)).fetchone()[0] == 0

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zwolnienie_vat.cofnij_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))
    assert blad.value.kod == "zwiazek.korekta_juz_zaksiegowana"
    assert conn.execute("SELECT COUNT(*) FROM zakup_zwiazany_ze_sprzedaza WHERE faktura_zakupu_id = ?", (z0,)).fetchone()[0] == 1
    assert len(_wpisy_korekty(conn, "2026-09")) == 1
