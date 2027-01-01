"""Realny E2E na `api-test.ksef.mf.gov.pl` —
mock nie jest dowodem: wystawienie
FA(3) jako NASZ prawdziwy sprzedawca (NIP 1122003017, self-signed
certyfikat testowy — dozwolony wyłącznie na środowisku testowym, patrz
`ksef/auth.py`), wysyłka przez `faktury.wystaw.wystaw` (cały łańcuch
produkcyjny, nie skrypt jednorazowy), odbiór numeru KSeF, próba odbioru
UPO, walidacja XSD (wykonana WEWNĄTRZ `wystaw` przed wysyłką — jeśli
ten test przejdzie, XML był poprawny wobec schemy).

Uruchomienie ręczne: `pytest -m ksef_test tests/test_faktury_wystaw_e2e_ksef_test.py -v -s`
Nie wchodzi do domyślnego `pytest` (patrz `pyproject.toml` `addopts`).

Konfiguracja: czyta PRAWDZIWY `config.toml` repo (żeby użyć prawdziwego
NIP-u sprzedawcy i prawdziwego `base_url` środowiska testowego KSeF), ale
NADPISUJE `[sciezki].biezace` na katalog pod `tmp_path` — faktura testowa
z prawdziwą treścią NIE ma prawa wylądować w `20_BIEZACE/` prawdziwego
repo. Baza danych to zawsze `tmp_path/test.db` (bezpiecznik
`core.db._czy_bezpiecznie_pod_pytest` i tak by to wymusił)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from tests.stare_fikstury import REPO_ROOT, wstaw_rachunek_wlasny_domyslny, XSD_DIR

pytestmark = pytest.mark.ksef_test

_NABYWCA_TEST_NIP = "1111111111"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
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
        "xsd": str(XSD_DIR),  # absolutna: pathlib ignoruje katalog_glowny po lewej
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane_surowe)


def _zbuduj_dane(numer: str, sprzedawca_nip: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date.today(),
        data_sprzedazy=date.today(),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=sprzedawca_nip,
            nazwa="kowalski.example Jan Kowalski",
            adres_l1="ul. Testowa E2E 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip=_NABYWCA_TEST_NIP,
            nazwa="Nabywca Testowy E2E",
            adres_l1="ul. Testowa 2",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Testowa usługa E2E, weryfikacja realnej wysyłki KSeF",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1.00"),
                stawka_vat="zw",
            ),
        ),
    )


def test_realny_e2e_wystawienie_i_wysylka_do_ksef_test(conn, cfg, capsys):
    """Dowód: prawdziwy numer KSeF i próba
    odbioru UPO z `api-test.ksef.mf.gov.pl`, jako nasz prawdziwy NIP
    (1122003017) sprzedawca, przez produkcyjną ścieżkę `faktury.wystaw`."""
    wynik = faktury_wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=lambda numer: _zbuduj_dane(numer, sprzedawca_nip=cfg.firma_nip),
        rok=date.today().year,
        nabywca_nip=_NABYWCA_TEST_NIP,
        tryb="online",
        srodowisko="test",
    )

    with capsys.disabled():
        print("\n--- DOWÓD E2E: api-test.ksef.mf.gov.pl ---")
        print(f"numer faktury (lokalny): {wynik.numer}")
        print(f"status: {wynik.status}")
        print(f"numer KSeF: {wynik.nr_ksef}")
        print(f"ścieżka XML (już zwalidowana wobec XSD FA(3) w wystaw()): {wynik.sciezka_xml}")
        print(f"ścieżka UPO: {wynik.sciezka_upo}")
        print("--------------------------------------------\n")

    # Kryterium akceptacji: prawdziwy numer KSeF, nie None/pusty string.
    assert wynik.nr_ksef, "Brak numeru KSeF — wysyłka do api-test.ksef.mf.gov.pl nie powiodła się."
    assert wynik.status in ("przyjeta", "wyslana")
    assert wynik.sciezka_xml.is_file()
    assert wynik.sciezka_xml.stat().st_size > 0

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (wynik.numer,)
    ).fetchone()
    assert wiersz["nr_ksef"] == wynik.nr_ksef
    assert wiersz["status"] == wynik.status
