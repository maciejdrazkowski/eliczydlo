"""Skrzynka pokazuje certyfikat KSeF, gdy do końca ważności zostaje 30 dni albo mniej.
Stan sekretów podstawiony: test czyta datę ważności z odpowiedzi, nie z pliku p12.
Testy przez `skrzynka_pracy` sprawdzają, że pozycja naprawdę trafia do skrzynki, a nie
tylko że prywatna funkcja źródła ją zwraca."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja

from eliczydlo.uslugi import skrzynka
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(ksef_srodowisko_domyslne="test")


def _podstaw_stan(monkeypatch, wygasa: str) -> None:
    # `offline_wygasa_tekst` czyta `_pozycje_certyfikatu_ksef` zawsze, więc atrapa ma je mieć (pusta = brak certyfikatu offline).
    stan = SimpleNamespace(
        certyfikat_srodowisko="test", certyfikat_wygasa_tekst=wygasa, offline_wygasa_tekst=""
    )
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


def _cfg_ksef(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "ksef": {"srodowisko_domyslne": "test"},
        },
    )


def _pozycje_skrzynki(cfg: Konfiguracja, conn, dzisiaj: date) -> dict:
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    # `skrzynka_pracy` łapie wyjątek źródła i zapisuje go w `bledy_zrodel`: bez tej kontroli
    # brak pozycji wyglądałby jak brak certyfikatu w sekretach.
    assert "Certyfikat KSeF" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    return {p.identyfikator: p for p in wynik.pozycje}


def test_certyfikat_ksef_30_dni_przed_koncem_daje_pozycje(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    pozycje = skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 4, 1))

    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 5, 1)
    assert pozycje[0].termin_tekst == "01.05.2027"
    assert pozycje[0].kategoria == "Terminy"
    assert pozycje[0].naprawa == "python -m eliczydlo ksef certyfikat-wniosek"


def test_certyfikat_ksef_31_dni_przed_koncem_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 3, 31)) == ()


def test_brak_certyfikatu_w_sekretach_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 4, 1)) == ()


def test_certyfikat_ksef_trafia_do_skrzynki_pracy(monkeypatch, tmp_path, conn):
    """Certyfikat wygasa 1.05.2027, dziś 1.04.2027: 30 dni, pozycja „Terminy” o identyfikatorze
    `certyfikat-ksef:test` z terminem 1.05.2027. Usunięcie źródła „Certyfikat KSeF” z listy go wykrywa."""
    _podstaw_stan(monkeypatch, "2027-05-01")

    pozycja = _pozycje_skrzynki(_cfg_ksef(tmp_path), conn, date(2027, 4, 1))["certyfikat-ksef:test"]

    assert pozycja.termin == date(2027, 5, 1)
    assert pozycja.termin_tekst == "01.05.2027"
    assert pozycja.kategoria == "Terminy"
    assert pozycja.naprawa == "python -m eliczydlo ksef certyfikat-wniosek"


def test_certyfikat_ksef_po_wygasnieciu_zostaje_w_skrzynce(monkeypatch, tmp_path, conn):
    """Certyfikat wygasł 31.03.2027, dziś 1.04.2027. Pozycja nie znika: ma termin w przeszłości,
    wagę „Wysoki” i zdanie z datą wygaśnięcia. Wtedy uwierzytelnienie już się nie uda."""
    _podstaw_stan(monkeypatch, "2027-03-31")

    pozycja = _pozycje_skrzynki(_cfg_ksef(tmp_path), conn, date(2027, 4, 1))["certyfikat-ksef:test"]

    assert pozycja.termin == date(2027, 3, 31)
    assert pozycja.termin_tekst == "Po terminie od wczoraj"
    assert pozycja.waga == "Wysoki"
    assert "wygasa 2027-03-31" in pozycja.zdanie


def _podstaw_stan_prod(monkeypatch, wygasa: str, offline_wygasa: str = "") -> None:
    stan = SimpleNamespace(
        certyfikat_srodowisko="prod", certyfikat_wygasa_tekst=wygasa, offline_wygasa_tekst=offline_wygasa
    )
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)


def _cfg_prod() -> SimpleNamespace:
    return SimpleNamespace(ksef_srodowisko_domyslne="prod")


def test_certyfikat_prod_przed_terminem_nie_wskazuje_polecenia_ktore_odmawia(monkeypatch):
    """Dla prod `ksef certyfikat-wniosek` zawsze odmawia. Certyfikat wygasa 1.05.2027, dziś 1.04.2027: pozycja jest,
    a naprawa mówi o aplikacji KSeF i pliku ksef-prod.p12, bo polecenie wniosku dla prod odmawia."""
    _podstaw_stan_prod(monkeypatch, "2027-05-01")

    (pozycja,) = skrzynka._pozycje_certyfikatu_ksef(_cfg_prod(), date(2027, 4, 1))

    assert pozycja.identyfikator == "certyfikat-ksef:prod"
    assert "certyfikat-wniosek" not in pozycja.naprawa
    assert "w aplikacji KSeF" in pozycja.naprawa and "ksef-prod.p12" in pozycja.naprawa
    assert "w aplikacji KSeF" in pozycja.zdanie
    assert "certyfikat-wniosek" not in pozycja.zdanie


def test_certyfikat_offline_prod_nie_wskazuje_polecenia_ktore_odmawia(monkeypatch):
    """Offline dla prod też nie składa się programem: naprawa wskazuje plik ksef-offline-prod.p12."""
    _podstaw_stan_prod(monkeypatch, "", offline_wygasa="2027-05-01")

    (pozycja,) = skrzynka._pozycje_certyfikatu_ksef(_cfg_prod(), date(2027, 4, 1))

    assert pozycja.identyfikator == "certyfikat-ksef-offline:prod"
    assert "certyfikat-wniosek" not in pozycja.naprawa
    assert "ksef-offline-prod.p12" in pozycja.naprawa
    assert "bez hasła" in pozycja.naprawa
