"""Testy `uslugi.skrzynka` dla poprawek przeglądu: braki konfiguracji, terminy spółki na ryczałcie,
PIT-8AR, PIT-4R i PIT-11 przy zaprzestaniu działalności oraz rozstrzyganie złożeń dwóch okresów z jednego roku.

Daty liczone ręcznie z przepisów, nie z kodu usługi. Każdy test dotyczy skutku widocznego w skrzynce albo w terminarzu."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


def _cfg_jdg(tmp_path: Path, *, podatnik: dict, data_rozpoczecia: date) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": podatnik,
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def test_brak_konfiguracji_jest_raz_a_nie_za_kazdy_miesiac(tmp_path: Path, conn: sqlite3.Connection):
    """JDG bez e-maila podatnika, działalność od 2025 r., żaden miesiąc nie zamknięty. Brak e-maila nie zależy
    od miesiąca, więc w skrzynce jest jedna pozycja `konfiguracja:` (nie po jednej na każdy z 13 miesięcy).
    Dzisiaj 29.08.2026: bieżący miesiąc i 12 wcześniejszych, czyli 13 przebiegów `_pozycje_rozliczenia`."""
    cfg = _cfg_jdg(
        tmp_path,
        podatnik={"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1980, 1, 1)},
        data_rozpoczecia=date(2025, 1, 1),
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 8, 29))

    braki = [p for p in wynik.pozycje if p.identyfikator.startswith("konfiguracja:")]
    assert len(braki) == 1
    assert braki[0].kategoria == "Zablokowane"
    assert braki[0].tytul == "Brakuje danych w config.toml"


def test_dosylka_w_terminie_podaje_od_kiedy_kara(tmp_path: Path, conn: sqlite3.Connection):
    """Faktura offline24 z 21.12.2026 ma dosyłkę do 22.12.2026 (następny dzień roboczy, art. 106nda ust. 2). Pozycja
    w terminie mówi, od kiedy grozi kara za niedosłanie: od 1.01.2028 (KSEF_KARY_OD), tak samo jak pozycja po terminie."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status)
        VALUES ('F/2026/12/1', 2026, 1, '2026-12-21', '2222222222', 'Nabywca',
                'ul. Testowa 1', '100.00', '23.00', '123.00', 'offline')
        """
    )
    conn.commit()
    cfg = _cfg_jdg(
        tmp_path,
        podatnik={
            "imie": "Jan",
            "nazwisko": "Testowy",
            "data_urodzenia": date(1980, 1, 1),
            "email": "jan@testowy.pl",
        },
        data_rozpoczecia=date(2026, 1, 1),
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 21))

    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("ksef-dosylka-w-terminie:")]
    assert len(pozycje) == 1
    assert "od 01.01.2028 za niedosłanie grozi kara z art. 106ni ust. 1 ustawy o VAT" in pozycje[0].zdanie
