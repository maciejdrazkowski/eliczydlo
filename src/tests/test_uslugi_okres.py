"""Usługa `uslugi.okres`: miesiąc startowy okna i strony oraz rok rozliczany.

Oczekiwane wartości liczone ręcznie z dat podanych w teście, nie z funkcji testowanej.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import okres as uslugi_okres
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 1)},
            "sciezki": {"baza_danych": "dane/eliczydlo.db"},
        },
    )


@pytest.fixture
def conn(cfg: Konfiguracja):
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize(
    ("dzisiaj", "start", "oczekiwany"),
    [
        (date(2026, 12, 14), None, "2026-11"),
        (date(2027, 1, 5), None, "2026-12"),
        (date(2026, 12, 14), date(2026, 12, 10), "2026-12"),
        (date(2026, 12, 14), date(2021, 3, 1), "2026-11"),
    ],
)
def test_miesiac_domyslny_to_poprzedni_miesiac_nie_wcześniej_niż_start(dzisiaj, start, oczekiwany):
    assert uslugi_okres.miesiac_domyslny(dzisiaj, start) == oczekiwany


def test_sasiedni_miesiac_przechodzi_przez_koniec_roku():
    assert uslugi_okres.sasiedni("2026-12", 1) == "2027-01"


@pytest.mark.parametrize(
    ("okres", "dzisiaj", "etykieta"),
    [
        ("2026-11", date(2026, 12, 14), "2025"),
        ("2026-12", date(2026, 12, 23), "2025"),
        ("2026-12", date(2027, 1, 10), "2026"),
    ],
)
def test_rok_rozliczany_jdg_to_ostatni_zakonczony_rok(conn, cfg, okres, dzisiaj, etykieta):
    rok = uslugi_okres.rok_rozliczany(cfg, conn, okres=okres, dzisiaj=dzisiaj)
    assert rok is not None
    assert rok.etykieta == etykieta
    assert rok.okres_id is None
