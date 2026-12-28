"""Testy `uslugi.podmiot` — ekran „Centrum systemu > Podmioty".

Kontrakt rozstrzyga wprost: baza ma dokładnie jednego właściciela
(`CHECK (id = 1)`, migracja 0016), więc `opis_srodowiska` zwraca zawsze
JEDEN `Podmiot`, nigdy listę."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import podmiot as uslugi_podmiot
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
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


def test_opis_srodowiska_zwraca_podmiot_i_stan_bazy(conn, cfg):
    oznacz_podmiot(conn, nip=NIP_TESTOWY, nazwa="Testowa")

    opis = uslugi_podmiot.opis_srodowiska(cfg, conn)

    assert opis.podmiot.entity_id == NIP_TESTOWY
    assert opis.podmiot.nazwa == "Testowa"
    assert opis.integralnosc == "ok"
    assert opis.migracje_zastosowane > 0
    assert opis.migracje_dostepne == opis.migracje_zastosowane
    assert opis.migracje_zalegle == ()


def test_opis_srodowiska_rozmiar_i_sciezka_pliku(conn, cfg):
    oznacz_podmiot(conn, nip=NIP_TESTOWY, nazwa="Testowa")

    opis = uslugi_podmiot.opis_srodowiska(cfg, conn)

    assert opis.sciezka_bazy == str(cfg.sciezka("baza_danych"))
    assert opis.sciezka_bazy.endswith("eliczydlo.db")
    # Kontrola pozytywna: plik bazy po migracjach na pewno nie jest pusty.
    assert opis.rozmiar_bazy_tekst != "0 B"


def test_opis_srodowiska_czyta_szybka_kontrole_a_nie_pelny_integrity_check(conn, cfg):
    """Ekran Podmioty czyta stan bazy przy każdym otwarciu, więc bierze `PRAGMA quick_check`,
    a pełny `integrity_check` zostaje w kopii i odtworzeniu. Wynik dla poprawnej bazy to „ok”.
    Ślad zapytań (`set_trace_callback`) ma `PRAGMA quick_check` i nie ma `PRAGMA integrity_check`.

    MUTACJA-DOWOD: powrót do `PRAGMA integrity_check` w `opis_srodowiska` czerwieni test."""
    oznacz_podmiot(conn, nip=NIP_TESTOWY, nazwa="Testowa")
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        opis = uslugi_podmiot.opis_srodowiska(cfg, conn)
    finally:
        conn.set_trace_callback(None)

    assert "PRAGMA quick_check" in zapytania
    assert "PRAGMA integrity_check" not in zapytania
    assert opis.integralnosc == "ok"


def test_opis_srodowiska_odmawia_gdy_baza_bez_podmiotu(conn, cfg):
    """Stan spoza normalnego biegu programu —
    `zapewnij_podmiot` zwykle likwiduje ten stan przed pokazaniem okna,
    ale `opis_srodowiska` sam też musi go odmówić, a nie zmyślić
    podmiota zerowego."""
    with pytest.raises(BazaError):
        uslugi_podmiot.opis_srodowiska(cfg, conn)
