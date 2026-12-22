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
