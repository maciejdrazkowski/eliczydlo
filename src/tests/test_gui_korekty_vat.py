"""Panel „Korekty odliczenia VAT” na ekranie VAT i JPK.

Prawdziwy `WatekBazy` i prawdziwe usługi. Przycisk pojazdu zakłada ten sam wiersz co CLI
`korekty-vat pojazd`, a odmowa usługi (zły numer faktury) nie zapisuje nic i nie wysyła zlecenia.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db, zegar
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.gui.dialogi_korekty_vat import PanelKorektVat
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import korekty_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu, zasiej_obrot_roku_poprzedniego
from tests.test_korekty_vat_uslugi import _wejscie_pojazdu


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _podmiot(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("korekty VAT: okno"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="jdg",
    )
    return core_config.wczytaj(sciezka_config=wynik.plik_config), wynik.sciezka_bazy


def _watek(qtbot, cfg, sciezka_bazy: Path, pomost_zadan, zamknij_watek) -> WatekBazy:
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return watek


def _zakup_bez_zrodla_w_bazie(cfg, sciezka_bazy: Path) -> int:
    # Zakup częściowy sprzed migracji 0407: źródło puste, zapis bez źródła odmawia, więc pusty wiersz robi UPDATE.
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
        rv.zasilanie_zakup(
            conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
        )
        conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
        conn.commit()
    finally:
        conn.close()
    return faktura


def test_zrodlo_z_panelu_zapisuje_pojazd_86a_tak_jak_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Zakup sprzed migracji 0407 na samochód z połową VAT dostaje źródło pojazd_86a z okna: ta sama usługa co CLI.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    faktura = _zakup_bez_zrodla_w_bazie(cfg, sciezka_bazy)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    assert panel._zrodlo_podstawa.count() == 5  # wybierz + cztery źródła z modelu
    panel._zrodlo_faktura.setText(str(faktura))
    panel._zrodlo_podstawa.setCurrentIndex(panel._zrodlo_podstawa.findData("pojazd_86a"))
    panel._przycisk_zrodlo.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Źródło proporcji zakupu"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        podstawa = conn.execute(
            "SELECT podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert podstawa == "pojazd_86a"
    assert "trafia do wyjaśnień" in panel._wynik.text()


def test_lista_zrodla_z_panelu_pokazuje_zakup_bez_zrodla(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    faktura = _zakup_bez_zrodla_w_bazie(cfg, sciezka_bazy)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._przycisk_zrodlo_lista.click()
    qtbot.waitUntil(lambda: f"#{faktura}" in panel._wynik.text(), timeout=5000)


def test_pole_szacunku_w_panelu_pojazdu_zapisuje_szacunek_jak_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Bez obrotu 2026 proporcja jest szacunkowa (art. 90 ust. 8): 0,8 przy udziale 50 % odlicza 40 %, czyli
    # VAT 230 zł × 0,4 = 92 zł w K_43, a źródłem jest szacunek_ust8.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._pojazd_faktura.setText(str(faktura))
    panel._pojazd_numer.setText("WA00001")
    panel._pojazd_udzial.setCurrentIndex(panel._pojazd_udzial.findData(50))
    panel._pojazd_rodzaj.setCurrentIndex(panel._pojazd_rodzaj.findData("nabycie"))
    panel._pojazd_szacunek.setText("0,8")
    panel._przycisk_pojazd.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Pojazd zapisany"), timeout=5000)

    assert "odliczenie 40 % (udział × proporcja art. 90 80 %)" in panel._wynik.text()
    assert "szacunek z art. 90 ust. 8" in panel._wynik.text()
    conn = db.polacz(sciezka_bazy)
    try:
        k_43, podstawa = conn.execute(
            "SELECT k_43, podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()
    finally:
        conn.close()
    assert Decimal(str(k_43)) == Decimal("92.00")
    assert podstawa == "szacunek_ust8"


def test_dane_srodka_z_panelu_zapisuja_rok_i_rodzaj_jak_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Zakup 2027 za 100 000 zł netto i 23 000 zł VAT z częściowym odliczeniem 50 %: wartość powyżej 15 000 zł, więc
    # panel podaje rok oddania i rodzaj (nie). Zapis idzie tą samą usługą co CLI `korekty-vat dane-srodka`.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="100000.00", vat="23000.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
        rv.zasilanie_zakup(
            conn,
            faktura,
            prawo_do_odliczenia="czesciowe",
            proporcja=Decimal("0.5"),
            podstawa_czesciowego="art90",
            srodek_trwaly=True,
        )
        conn.commit()
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._dane_faktura.setText(str(faktura))
    panel._dane_rok.setText("2027")
    panel._dane_nieruchomosc.setCurrentIndex(panel._dane_nieruchomosc.findData("nie"))
    panel._przycisk_dane.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Dane środka zapisane"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == (2027, 0)


def test_pojazd_z_panelu_zaklada_ten_sam_wiersz_co_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        zasiej_obrot_roku_poprzedniego(conn, 2027)
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._pojazd_faktura.setText(str(faktura))
    panel._pojazd_numer.setText("WA00001")
    panel._pojazd_udzial.setCurrentIndex(panel._pojazd_udzial.findData(50))
    # Rodzaj wiersza nie ma wartości startowej (program nie zgaduje nabycia od wydatku), więc test go wybiera.
    panel._pojazd_rodzaj.setCurrentIndex(panel._pojazd_rodzaj.findData("nabycie"))
    panel._przycisk_pojazd.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Pojazd zapisany"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()
    finally:
        conn.close()
    assert wiersz is not None and str(wiersz[0]) == "0.5"


def test_zmiana_z_panelu_z_rokiem_i_rodzajem_zapisuje_wpis_jak_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Zakup 2024, VAT 10 000 zł, zmiana w 2026 na pełne: panel podaje rok i rodzaj, a wpis powstaje także w CLI.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("2026-03-01")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("pelne"))
    panel._zmiana_rok.setText("2024")
    panel._zmiana_nieruchomosc.setCurrentIndex(panel._zmiana_nieruchomosc.findData("nie"))
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Zmiana przeznaczenia zapisana"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute(
            "SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert liczba == 1


def test_zmiana_z_panelu_bez_roku_oddania_pokazuje_odmowe(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("2026-03-01")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("pelne"))
    panel._zmiana_nieruchomosc.setCurrentIndex(panel._zmiana_nieruchomosc.findData("nie"))
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: "roku oddania" in panel._wynik.text(), timeout=5000)
    assert panel._przycisk_zmiana.isEnabled()


def test_zmiana_z_panelu_do_15000_z_miesiacem_zapisuje_wpis(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Netto 12 000 zł, VAT 2 760 zł odliczony w całości, oddany w 03.2027. Środka nie ma w ewidencji,
    # więc panel podaje miesiąc oddania (art. 91 ust. 7c), a zmiana zapisuje się jak w usłudze.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        oznacz_profil_vat(conn)
        faktura = _dodaj_fakture_zakupu(
            conn, netto="12000.00", vat="2760.00", data="2027-01-15", przyjecie_ksef="2027-01-15"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("2027-10-01")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("brak"))
    panel._zmiana_rok.setText("2027")
    panel._zmiana_miesiac.setText("3")
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Zmiana przeznaczenia zapisana"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        miesiac = conn.execute(
            "SELECT miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert miesiac == 3


def test_pusty_numer_nie_wysyla_zlecenia_i_mowi_co_poprawic(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._ulga_faktura.setText("  ")
    panel._przycisk_ulga.click()

    assert panel._wynik.text() == "Numer faktury sprzedaży: podaj numer z faktury."
    assert panel._przycisk_ulga.isEnabled()


def test_proporcja_z_panelu_pokazuje_zdania_z_uslugi(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Bez obrotu w 2026 proporcja jest szacunkowa (ust. 8): panel pokazuje zdanie z usługi,
    # tak samo jak CLI `korekty-vat proporcja` i strona.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._rok_proporcji.setValue(2027)
    panel._przycisk_proporcja.click()

    qtbot.waitUntil(lambda: "Proporcja za 2027: szacunkowa (art. 90 ust. 8)" in panel._wynik.text(), timeout=5000)
    assert panel._przycisk_proporcja.isEnabled()


def test_zmiana_przeznaczenia_z_panelu_zapisuje_wiersz_jak_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Środek za 24 600 zł (netto 20 000 + VAT 4 600 nieodliczony) przekracza próg 15 000 zł z art. 91
    # ust. 7a, więc zmiana z prawa 'brak' na 'pełne' od 1.01.2027 jest dozwolona. Wiersz zmiany
    # to skutek w bazie; komunikat panelu podaje jego id.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("2027-01-01")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("pelne"))
    panel._zmiana_nieruchomosc.setCurrentIndex(panel._zmiana_nieruchomosc.findData("nie"))
    # Środka nie ma w ewidencji KPiR, więc przy wartości powyżej 15 000 zł rok oddania jest wymagany.
    panel._zmiana_rok.setText("2026")
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Zmiana przeznaczenia zapisana"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT id, data_zmiany, prawo_do_odliczenia FROM rejestr_vat_zmiana_przeznaczenia "
            "WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchall()
    finally:
        conn.close()
    assert len(wiersze) == 1
    wiersz_id, data_zmiany, prawo = wiersze[0]
    assert (data_zmiany, prawo) == ("2027-01-01", "pelne")
    assert panel._wynik.text() == f"Zmiana przeznaczenia zapisana (id {wiersz_id}). Korekta idzie do K_44 w JPK."
    assert panel._przycisk_zmiana.isEnabled()


def test_zmiana_przeznaczenia_ze_zla_data_nie_zapisuje_wiersza(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("1.01.2027")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("pelne"))
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Odmowa:"), timeout=5000)

    assert panel._wynik.text().startswith("Odmowa: Data zmiany musi mieć postać RRRR-MM-DD")
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute(
            "SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0
    assert panel._przycisk_zmiana.isEnabled()


def test_ulga_na_zle_dlugi_z_panelu_zapisuje_korekte_w_okresie_ulgi(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    # Faktura sprzedaży netto 1 000 zł, VAT 230 zł, termin płatności 10.01.2026, brak zapłaty.
    # 90 dni od 10.01.2026 to 10.04.2026, więc ulga od 11.04 i okres korekty to kwiecień 2026
    # (art. 89a ust. 1a, ust. 1). Termin z XML jest podmieniony, bo usługa czyta go z dokumentu.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_sprzedazy(conn, data="2026-01-05")
        rv.zasilanie_sprzedaz(conn, faktura)
        conn.execute(
            "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', "
            "netto = '1000.00', vat = '230.00', brutto = '1230.00', "
            "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
            (faktura,),
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 1, 10))
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._ulga_faktura.setText(str(faktura))
    panel._przycisk_ulga.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Ulga zastosowana"), timeout=5000)

    assert panel._wynik.text() == "Ulga zastosowana. Korekta podatku należnego wejdzie do JPK za 2026-04."
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT stawka, okres, netto, vat FROM rejestr_vat_zle_dlugi WHERE faktura_sprzedazy_id = ?",
            (faktura,),
        ).fetchall()
    finally:
        conn.close()
    assert len(wiersze) == 1
    stawka, okres, netto, vat = wiersze[0]
    assert (stawka, okres) == ("23", "2026-04")
    assert Decimal(netto) == Decimal("1000")
    assert Decimal(vat) == Decimal("230")
    assert panel._przycisk_ulga.isEnabled()


def test_udzial_pojazdu_i_prog_korekty_w_panelu_z_rejestru(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    from PySide6.QtWidgets import QLabel

    for klucz, wartosc in (
        (rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, Decimal("0.3")),
        (rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, Decimal("16000")),
    ):
        nowe = tuple(replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
        monkeypatch.setattr(rejestr_regul, "REGULY", nowe)
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    assert panel._pojazd_udzial.itemText(0) == "30 % VAT"
    assert panel._pojazd_udzial.itemText(1) == "100 % VAT"
    assert panel._zmiana_miesiac.placeholderText() == "MM, tylko do 16 000 zł bez ewidencji"
    etykiety = [etykieta.text() for etykieta in panel.findChildren(QLabel)]
    assert "Miesiąc oddania (do 16 000 zł, bez ewidencji):" in etykiety


def test_terminy_vat26_bez_pojazdow_mowi_brak_terminow(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Ta sama usługa co CLI `korekty-vat vat26`: pusta ewidencja to zdanie, nie pusty ekran.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._przycisk_terminy.click()

    qtbot.waitUntil(lambda: panel._wynik.text() != "", timeout=5000)
    assert panel._wynik.text().startswith("Nie ma terminów VAT-26. Termin ma tylko pojazd")
    assert panel._przycisk_terminy.isEnabled()


def test_terminy_vat26_pokazuje_termin_wpisanego_pojazdu(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    # Zegar stoi przed terminem 25.02.2027 (wiersz z „po terminie” zależy od dnia), więc wynik nie zależy od daty uruchomienia.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 1, 20, 10, 0).astimezone())
    # Pojazd wpisany usługą przed otwarciem panelu: wiersz terminu VAT-26 z datą i numerem faktury.
    # Termin ma tylko pojazd wyłącznie do działalności z ewidencją (art. 86a ust. 12), stąd 100 % z ewidencją.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = db.polacz(sciezka_bazy)
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
        _wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
            ewidencja_przebiegu=True,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            kontekst=kontekst_testowy("panel VAT-26: pojazd"),
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._przycisk_terminy.click()

    qtbot.waitUntil(lambda: panel._wynik.text() != "", timeout=5000)
    assert "2027-02-25  VAT-26 za zakup" in panel._wynik.text()
    assert f"(faktura #{faktura})" in panel._wynik.text()


def test_pojazd_z_panelu_z_przebiegiem_przewozem_i_srodkiem_zapisuje_kolumny(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Pełne odliczenie (100 %) z ewidencją przebiegu, przewozem 10 osób i środkiem trwałym: każde zaznaczone pole
    # trafia do wiersza pojazdu i do rejestru zakupu. Rachunek ręczny: netto 1 000 zł, VAT 230 zł, proporcja 100 %,
    # więc K_40 = 1 000 zł (netto środka) i K_41 = 230 zł (cały VAT).
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        zasiej_obrot_roku_poprzedniego(conn, 2027)
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._pojazd_faktura.setText(str(faktura))
    panel._pojazd_numer.setText("WA00001")
    panel._pojazd_udzial.setCurrentIndex(panel._pojazd_udzial.findData(100))
    panel._pojazd_rodzaj.setCurrentIndex(panel._pojazd_rodzaj.findData("nabycie"))
    panel._pojazd_przebieg.setChecked(True)
    panel._pojazd_przewoz.setChecked(True)
    panel._pojazd_srodek.setChecked(True)
    panel._przycisk_pojazd.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Pojazd zapisany"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        pojazd = conn.execute(
            "SELECT udzial, przewoz_10_osob, ewidencja_przebiegu, konstrukcja_wyklucza_prywatne, "
            "odprzedaz_najem_bez_ewidencji, numer_pojazdu, rodzaj_wiersza "
            "FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchone()
        zakup = conn.execute(
            "SELECT srodek_trwaly, prawo_do_odliczenia, k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchone()
    finally:
        conn.close()
    assert tuple(pojazd) == ("1", 1, 1, 0, 0, "WA00001", "nabycie")
    assert (zakup[0], zakup[1]) == (1, "pelne")
    assert (Decimal(zakup[2]), Decimal(zakup[3])) == (Decimal("1000"), Decimal("230"))


def test_zmiana_na_tak_z_proporcja_czesciowa_daje_10_lat_i_harmonogram_k44(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Środek z 2024: netto 20 000 zł, VAT 10 000 zł nieodliczony, wartość początkowa 30 000 zł. Od 1.03.2026
    # odliczenie 50 % (zmiana z 0 %), nieruchomość „tak”, więc okres korekty to 10 lat (art. 91 ust. 2). Różnica 50 % z 10 000 zł
    # to 5 000 zł, po 500 zł rocznie. Zmiana obejmuje lata 2026-2033 (8 rat), każda w deklaracji za rok następny
    # (klucze 2027-01 ... 2034-01), razem 4 000 zł.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._zmiana_faktura.setText(str(faktura))
    panel._zmiana_od.setText("2026-03-01")
    panel._zmiana_prawo.setCurrentIndex(panel._zmiana_prawo.findData("czesciowe"))
    panel._zmiana_proporcja.setText("50")
    panel._zmiana_rok.setText("2024")
    panel._zmiana_nieruchomosc.setCurrentIndex(panel._zmiana_nieruchomosc.findData("tak"))
    panel._przycisk_zmiana.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Zmiana przeznaczenia zapisana"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        nieruchomosc = conn.execute(
            "SELECT nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0]
        zmiana = conn.execute(
            "SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zmiana_przeznaczenia "
            "WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchone()
    finally:
        conn.close()
    assert nieruchomosc == 1
    assert zmiana[0] == "czesciowe"
    assert Decimal(zmiana[1]) == Decimal("0.5")

    panel._harmonogram_faktura.setText(str(faktura))
    panel._przycisk_harmonogram.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("K_44"), timeout=5000)
    # Każda linia to `K_44 <kwota> zł w deklaracji za <okres>`. Kwotę porównuję jako liczbę, bez zapisu z zerami.
    pary = sorted(
        (linia.removeprefix("K_44 ").split(" zł w deklaracji za ")[1], Decimal(linia.removeprefix("K_44 ").split(" zł ")[0]))
        for linia in panel._wynik.text().split("\n")
    )
    assert pary == sorted((f"{rok}-01", Decimal("500")) for rok in range(2027, 2035))
    assert panel._przycisk_harmonogram.isEnabled()


def test_odnotowanie_vat26_w_terminie_pokazuje_potwierdzenie(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Udane odnotowanie daty złożenia w terminie: wynik w oknie to potwierdzenie z numerem i datą, a nie pusty napis.
    Zegar 20.04.2026 (przed terminem 27.04.2026), data złożenia 20.03.2026, więc zdanie o skutku nie wraca.

    Przed poprawką usługa zwraca pusty napis, a okno wpisuje go do pola wyniku, więc użytkownik nie wie, czy zapisano."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 4, 20, 10, 0).astimezone())
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_profil_vat(conn)
        faktura = _dodaj_fakture_zakupu(
            conn, nr_ksef="9999999999-20260310-ABCDEF000501-A1", netto="1000.00", vat="230.00",
            data="2026-03-10", przyjecie_ksef="2026-03-10",
        )
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="wydatek", udzial_procent=100,
            ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._vat26_numer.setText("WA00001")
    panel._vat26_data.setText("2026-03-20")
    panel._przycisk_vat26.click()

    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Odnotowano"), timeout=5000)
    assert panel._wynik.text() == "Odnotowano złożenie VAT-26 za pojazd WA00001 z 2026-03-20."
    assert panel._przycisk_vat26.isEnabled()


def test_odnotowanie_vat26_po_odmowie_odblokowuje_przycisk(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Pojazdu o tym numerze nie ma w rejestrze VAT: usługa odmawia przed zapisem, a odmowa idzie przez router_bledow
    # do panelu, który odblokowuje przycisk. Data 20.03.2026 jest przeszła, więc odmowa dotyczy numeru, nie daty.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._vat26_numer.setText("XX00001")
    panel._vat26_data.setText("2026-03-20")
    panel._przycisk_vat26.click()

    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Odmowa:"), timeout=5000)
    assert panel._wynik.text().startswith("Odmowa: W rejestrze VAT nie ma pojazdu XX00001.")
    assert panel._przycisk_vat26.isEnabled()
