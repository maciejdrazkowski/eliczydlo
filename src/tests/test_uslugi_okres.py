"""Usługa `uslugi.okres`: miesiąc startowy okna i strony oraz rok rozliczany.

Oczekiwane wartości liczone ręcznie z dat podanych w teście, nie z funkcji testowanej.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import model as ksiegi_model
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


@pytest.fixture
def cfg_spolki(tmp_path: Path) -> Konfiguracja:
    """Ta sama baza co `cfg` (ten sam katalog), ale podmiot to spółka z o.o. (księgi handlowe)."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 1)},
            "sciezki": {"baza_danych": "dane/eliczydlo.db"},
        },
    )


def test_rok_rozliczany_spolki_okres_trwajacy_oddaje_poprzedni_po_nazwie(conn, cfg_spolki):
    """Okresy obrotowe spółki nie są kalendarzowe: 2025/2026 i 2026/2027 (od 1 kwietnia).

    Okres trwający w miesiącu granicy nie jest rozliczany, rozliczany jest poprzedni, już zakończony.
    Etykieta to nazwa okresu, a nie rok kalendarzowy.
    """
    poprzedni = ksiegi_model.otworz_okres(conn, nazwa="2025/2026", data_od=date(2025, 4, 1), data_do=date(2026, 3, 31))
    biezacy = ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 4, 1), data_do=date(2027, 3, 31))

    # Grudzień 2026: okres 2026/2027 trwa (kończy się 31.03.2027), więc rozliczany jest 2025/2026.
    rok = uslugi_okres.rok_rozliczany(cfg_spolki, conn, okres="2026-12", dzisiaj=date(2026, 12, 14))
    assert rok == uslugi_okres.RokRozliczany(
        od=date(2025, 4, 1), do=date(2026, 3, 31), etykieta="2025/2026", okres_id=poprzedni
    )

    # Ten sam okres, ale dzisiaj jest już po jego końcu: granica to 31.12.2026, okres 2026/2027 nadal trwa.
    rok = uslugi_okres.rok_rozliczany(cfg_spolki, conn, okres="2026-12", dzisiaj=date(2027, 4, 10))
    assert rok is not None and rok.okres_id == poprzedni

    # Marzec 2027 kończy okres 2026/2027 tego samego dnia, więc jest już rozliczany.
    rok = uslugi_okres.rok_rozliczany(cfg_spolki, conn, okres="2027-03", dzisiaj=date(2027, 4, 10))
    assert rok == uslugi_okres.RokRozliczany(
        od=date(2026, 4, 1), do=date(2027, 3, 31), etykieta="2026/2027", okres_id=biezacy
    )


def test_rok_rozliczany_spolki_miesiac_poza_okresami_oddaje_ostatni_zakonczony(conn, cfg_spolki):
    """Styczeń 2027, zanim otwarto okres 2027: ostatni zakończony okres (2026) jest rozliczany, nie None."""
    zakonczony = ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))

    rok = uslugi_okres.rok_rozliczany(cfg_spolki, conn, okres="2027-01", dzisiaj=date(2027, 1, 10))
    assert rok == uslugi_okres.RokRozliczany(
        od=date(2026, 1, 1), do=date(2026, 12, 31), etykieta="2026", okres_id=zakonczony
    )
