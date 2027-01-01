"""Realny E2E na `api-test.ksef.mf.gov.pl` DLA ŚCIEŻKI GUI (
kryterium przejścia z założeń: "faktura wystawiona z okna przechodzi
walidację XSD i wraca z numerem KSeF ze środowiska testowego").

Woła WPROST `gui.polecenia.wystaw_fakture` — DOKŁADNIE tę samą funkcję,
którą `gui.kreator_faktury.KreatorFakturyDialog._wyslij` wysyła do
`WatekBazy.wykonaj` z okna kreatora. Nie prowadzi prawdziwych
widgetów Qt przeciwko prawdziwej sieci (kruche, bez potrzeby — sama
kompozycja `wystaw_fakture -> uslugi.faktury.wystaw_i_zaksieguj ->
faktury.wystaw.wystaw` jest tu dowodzona, a wiązanie widgetów z tą
funkcją jest już pokryte mockiem w `test_gui_faktury_sprzedaz.py`).

Uruchomienie ręczne: `pytest -m ksef_test tests/test_gui_faktury_e2e_ksef_test.py -v -s`

Konfiguracja: czyta PRAWDZIWY `config.toml` repo (prawdziwy NIP
sprzedawcy, prawdziwy `base_url` środowiska testowego), ale NADPISUJE
`[sciezki].biezace` na katalog pod `tmp_path` — dokładnie wzorzec
`test_faktury_wystaw_e2e_ksef_test.py`. Baza to zawsze `tmp_path/test.db`."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.gui import polecenia
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import REPO_ROOT, XSD_DIR, kontekst_testowy, wstaw_rachunek_wlasny_domyslny

pytestmark = pytest.mark.ksef_test

_NABYWCA_TEST_NIP = "1111111111"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    # Wymóg (kpir.model.wymagaj_remanent) — `wystaw_fakture`
    # przez `uslugi.faktury.wystaw_i_zaksieguj` od razu księguje przychód.
    # Spis z 1 stycznia bieżącego roku: KPiR odmawia spisu, którego rok różni się od roku remanentu,
    # a stała data z 2026 roku przestałaby pasować od 1 stycznia 2027.
    rok = date.today().year
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    cfg_prawdziwy = core_config.wczytaj(katalog_glowny=REPO_ROOT)
    dane_surowe = dict(cfg_prawdziwy.dane_surowe)
    dane_surowe["sciezki"] = {
        **cfg_prawdziwy.dane_surowe["sciezki"],
        "biezace": "biezace",  # pod tmp_path — NIGDY prawdziwy 20_BIEZACE
        "eksport": "eksport",
        "xsd": str(XSD_DIR),
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane_surowe)


def _zbuduj_dane(numer: str, sprzedawca_nip: str) -> DaneFaktury:
    """Dokładnie ta forma `DaneFaktury`, jaką buduje
    `KreatorFakturyDialog._wyslij.zbuduj_dane` z pól formularza — patrz
    `gui/kreator_faktury.py`."""
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date.today(),
        data_sprzedazy=date.today(),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=sprzedawca_nip,
            nazwa="kowalski.example Jan Kowalski",
            adres_l1="ul. Testowa GUI E2E 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip=_NABYWCA_TEST_NIP,
            nazwa="Nabywca Testowy GUI E2E",
            adres_l1="ul. Testowa 2",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Testowa usługa GUI E2E, weryfikacja wysyłki z okna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1.00"),
                stawka_vat="zw",
            ),
        ),
        termin_platnosci=date.today(),
    )


def test_realny_e2e_wystawienie_z_gui_polecenia_do_ksef_test(conn, cfg, capsys):
    """Dowód wymagany przez prawdziwy numer KSeF z
    `api-test.ksef.mf.gov.pl`, wysłany PRZEZ funkcję, którą wywołuje
    okno kreatora (`gui.polecenia.wystaw_fakture`), z zaksięgowaniem w
    KPIR (kolumna 3 = nr KSeF)."""
    rok = date.today().year
    wynik = polecenia.wystaw_fakture(
        cfg,
        conn,
        zbuduj_dane=lambda numer: _zbuduj_dane(numer, sprzedawca_nip=cfg.firma_nip),
        kontekst=kontekst_testowy("gui: wystawienie faktury z okna"),
        rok=rok,
        nabywca_nip=_NABYWCA_TEST_NIP,
        srodowisko="test",
    )

    wystawienie = wynik.wystawienie
    with capsys.disabled():
        print("\n--- DOWÓD E2E (GUI): api-test.ksef.mf.gov.pl ---")
        print(f"numer faktury (lokalny): {wystawienie.numer}")
        print(f"status: {wystawienie.status}")
        print(f"numer KSeF: {wystawienie.nr_ksef}")
        print(f"ścieżka XML (zwalidowana wobec XSD FA(3) w wystaw()): {wystawienie.sciezka_xml}")
        print(f"ścieżka PDF (faktury.wizualizacja.generuj_pdf): {wynik.sciezka_pdf}")
        print(f"kpir_wpis_id: {wynik.kpir_wpis_id}")
        print("-----------------------------------------------------------\n")

    assert wystawienie.nr_ksef, "Brak numeru KSeF — wysyłka z funkcji GUI do api-test nie powiodła się."
    assert wystawienie.status in ("przyjeta", "wyslana")
    assert wystawienie.sciezka_xml.is_file()
    assert wynik.sciezka_pdf.is_file()

    conn.row_factory = sqlite3.Row
    kpir_wiersz = conn.execute(
        "SELECT kol3_nr_ksef FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    assert kpir_wiersz["kol3_nr_ksef"] == wystawienie.nr_ksef
