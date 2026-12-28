"""Silnik sytuacji podatkowych: `uslugi.sytuacje.silnik`, wykrywacz B01 i liczenia.

Zaległości podaje podmieniona `zaleglosci` z pozycjami budowanymi w teście. Odsetki przechodzą przez
prawdziwe `_z_odsetkami`, więc liczy je ten sam kod co w programie. Liczby policzono ręcznie:
- VAT 8 000 zł za 2026-10, termin 25.11.2026 (środa), dzień 23.12.2026: 28 dni po terminie.
- odsetki 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł.
- odsetki z mnożnikiem 150 %: 8 000 × 10,50 % × 1,5 × 28 / 365 = 96,66 zł, do złotych 97 zł.
- razem 8 000 + 64 = 8 064 zł.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import karty_sytuacji
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.sytuacje import silnik
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat

DZIS = date(2026, 12, 23)
TERMIN_VAT = date(2026, 11, 25)
KLUCZ = "JPK_V7M:2026-10"


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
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
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "sytuacje.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def zaleglosci_podmiotu(monkeypatch: pytest.MonkeyPatch) -> dict:
    stan: dict = {"wynik": None}

    def podmiana(cfg, conn, *, dzisiaj=None, z_kopii=False):
        if isinstance(stan["wynik"], Exception):
            raise stan["wynik"]
        return stan["wynik"]

    monkeypatch.setattr(uslugi_zaleglosci, "zaleglosci", podmiana)
    return stan


def _pozycja(obowiazek: str, czego_brak: str, okres: str, termin, brakuje: Decimal | None = None):
    return uslugi_zaleglosci.Zaleglosc(
        obowiazek=obowiazek,
        czego_brak=czego_brak,
        okres=okres,
        termin=termin,
        termin_ustawowy=termin,
        dni_po_terminie=(DZIS - termin).days,
        brakuje=brakuje,
        zdanie="",
        naprawa="",
    )


def _zaleglosci(*pozycje, nie_sprawdzono=()):
    gotowe = tuple(uslugi_zaleglosci._z_odsetkami(p, DZIS) for p in pozycje)
    return uslugi_zaleglosci.Zaleglosci(na_dzien=DZIS, pozycje=gotowe, nie_sprawdzono=tuple(nie_sprawdzono))


def _vat_8000_bez_jpk():
    return _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
    )


def test_vat_bez_jpk_daje_jeden_wiersz_b01_z_odsetkami_i_razem(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    assert wynik.wiersze[0].karta == "B01"
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "8000,00 zł"
    assert liczby["Odsetki na dziś"] == "64,00 zł"
    assert liczby["Odsetki przy ujawnieniu przez urząd"] == "97,00 zł"
    assert liczby["Razem do zapłaty"] == "8064,00 zł"
    assert liczby["Liczba kolejnych okresów bez JPK"] == "1"


def test_bez_odpowiedzi_zadne_wyjscie_nie_jest_mozliwe_i_pytan_najwyzej_trzy(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert widok.wazna
    assert all(wyjscie.stan != "mozliwe" for wyjscie in widok.wyjscia)
    assert len(widok.pytania) <= 3


def test_zaplacony_vat_daje_zero_i_nie_pyta_o_calosc(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT))

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "0,00 zł"
    assert liczby["Razem do zapłaty"] == "0,00 zł"
    assert "moze_zaplacic" not in [pytanie.fakt for pytanie in widok.pytania]


def test_odmowa_wyliczenia_vat_daje_kwoty_program_nie_zna_z_powodem(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        nie_sprawdzono=(
            uslugi_zaleglosci.Nieustalone("2026-10", "wpłata VAT", "wpłata VAT: nie umiemy policzyć VAT."),
        ),
    )

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"].startswith("kwoty program nie zna")
    assert "nie umiemy policzyć VAT" in liczby["Zaległy VAT za okres"]
    assert liczby["Razem do zapłaty"].startswith("kwoty program nie zna")


def test_dwa_okresy_bez_jpk_daja_wiersz_najstarszego_i_inne_z_pozycja(cfg, conn, zaleglosci_podmiotu):
    termin_wrzesnia = date(2026, 10, 26)
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-09", termin_wrzesnia),
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
    )

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert len(wynik.wiersze) == 1
    wiersz = wynik.wiersze[0]
    assert wiersz.klucz == "JPK_V7M:2026-09"
    assert [(inne.klucz, inne.pozycja_skrzynki) for inne in wiersz.inne] == [
        ("JPK_V7M:2026-10", "zalegle:JPK_V7M:2026-10:złożenie")
    ]


def test_wyjatek_wykrywacza_idzie_do_nie_sprawdzono_i_nie_gasi_reszty(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = RuntimeError("uszkodzone dane")

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert wynik.wiersze == ()
    assert any(karta == "B01" and "uszkodzone dane" in powod for karta, powod in wynik.nie_sprawdzono)


def test_odczyt_nie_zapisuje_i_kod_stanu_zgadza_sie_z_kod_planu(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    przed = conn.total_changes

    silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert conn.total_changes == przed
    assert plan_zmiany.kod_planu(json.loads(widok.stan_kodu)) == widok.kod_stanu


def test_po_dacie_waznosci_zostaje_sytuacja_i_termin_bez_wyjsc(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    dzien = karty_sytuacji.karta("B01").wazna_do + timedelta(days=1)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=dzien)

    assert not widok.wazna
    assert widok.wyjscia == ()
    assert "25.11.2026" in widok.do_kiedy
    assert widok.komunikat
