"""Numer rachunku własnego w imporcie CSV: ten sam rachunek w innym zapisie daje ten sam klucz
idempotencji, a literówka w numerze zatrzymuje import przed zapisem."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bank import csv_import as bcsv
from eliczydlo.bank import model as bank_model
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import bank as uslugi_bank
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

# Poprawny IBAN PL (suma kontrolna MOD 97-10 się zgadza), zapisany bez prefiksu PL.
NRB_BEZ_PREFIKSU = "61109010140000071219812874"
NRB_Z_ODSTEPAMI = "PL61 1090 1014 0000 0712 1981 2874"

# Dwie identyczne pozycje bez salda i bez referencji: w pliku to dwie różne transakcje.
CSV = (
    "Data operacji;Opis operacji;Kwota\n"
    "2026-09-05;Oplata za prowadzenie;-15,00\n"
    "2026-09-05;Oplata za prowadzenie;-15,00\n"
)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "zus": {"rachunek_skladkowy": "61 1090 1014 0000 0712 1981 2874"},
        },
    )


def test_rachunek_z_prefiksem_i_bez_niego_daje_jeden_zapis(tmp_path):
    bez_prefiksu = bcsv.parsuj(CSV, "wyciag.csv", rachunek_wlasny_domyslny=NRB_BEZ_PREFIKSU)
    z_odstepami = bcsv.parsuj(CSV, "wyciag.csv", rachunek_wlasny_domyslny=NRB_Z_ODSTEPAMI)
    assert {p.rachunek_wlasny for p in bez_prefiksu + z_odstepami} == {"PL" + NRB_BEZ_PREFIKSU}


def test_ponowny_import_tego_samego_wyciagu_w_innym_zapisie_rachunku_nic_nie_dopisuje(conn):
    pierwszy = bank_model.importuj(
        conn, bcsv.parsuj(CSV, "wyciag.csv", rachunek_wlasny_domyslny=NRB_BEZ_PREFIKSU)
    )
    assert len(pierwszy.zaimportowane) == 2
    ponowny = bank_model.importuj(
        conn, bcsv.parsuj(CSV, "wyciag.csv", rachunek_wlasny_domyslny=NRB_Z_ODSTEPAMI)
    )
    assert (ponowny.zaimportowane, ponowny.pominiete_duplikaty) == ((), 2)
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_literowka_w_rachunku_wlasnym_odmawia_importu_przed_zapisem(conn, cfg, tmp_path):
    plik = tmp_path / "wyciag.csv"
    plik.write_text(CSV, encoding="utf-8")
    # Ostatnia cyfra zmieniona z 4 na 5: suma kontrolna MOD 97 przestaje się zgadzać.
    with pytest.raises(BankError) as blad:
        uslugi_bank.importuj_csv_i_eksportuj(
            cfg,
            conn,
            plik,
            kontekst=kontekst_testowy("import z literówką w rachunku"),
            rachunek_wlasny="PL61109010140000071219812875",
        )
    assert blad.value.kod == "bank.rachunek_bankowy"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 0
