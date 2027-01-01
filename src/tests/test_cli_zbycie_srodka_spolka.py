"""Zbycie własnego środka trwałego przez spółkę w zawieszeniu, przez `faktury wystaw` (CLI).

Spółka prowadzi księgi rachunkowe, więc tor `_wystaw_fakture_w_ksiegach` obsługuje tę komendę. Flaga
`--zbycie-srodka-trwalego` musi tam dojść do `faktury.wystaw`, bo tam zapada decyzja o odmowie z kodem
`faktury.sprzedaz_w_zawieszeniu`. Bez przekazania flagi spółka nie mogłaby sprzedać własnego środka trwałego
w zawieszeniu nawet z jawnym wskazaniem wystawiającego.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel, i czytają bazę SELECT-em.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
# Cały luty: zawieszenie na pełny miesiąc luty przechodzi bez minimalnego okresu (art. 23 ust. 3).
_ZAWIESZENIE_OD = "2027-02-01"
_ZAWIESZENIE_DO = "2027-02-28"
_DATA_SPRZEDAZY = "2027-02-10"
_TERMIN = "2027-03-24"
_NIP_NABYWCY = "1111111111"
_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def spolka_w_zawieszeniu(tmp_path: Path) -> Path:
    """Spółka z o.o. z okresem obrotowym, planem kont i rachunkiem własnym, wpisana do KRS w zawieszeniu
    na cały luty 2027. Ten sam kształt startu co w `test_cli_faktury_wystaw_spolka.py`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    assert main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa",
                 "--od", _START.isoformat()]) == 0
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    assert main(["--config", str(plik), "bank", "rachunek", "dodaj", "--waluta", "PLN",
                 "--nazwa", "Testowa sp. z o.o.",
                 "--iban", _IBAN_WLASNY, "--domyslny"]) == 0
    assert main(["--config", str(plik), "podatki", "zawieszenie", "dodaj",
                 "--od", _ZAWIESZENIE_OD, "--do", _ZAWIESZENIE_DO,
                 "--podstawa", "wpis do KRS 1/2027"]) == 0
    return plik


def _baza(plik: Path) -> sqlite3.Connection:
    return db.polacz(plik.parent / "dane" / "eliczydlo.db")


def _ile(plik: Path, tabela: str) -> int:
    conn = _baza(plik)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()


def _wystaw(plik: Path, *dodatkowe: str) -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2027",
        "--data", _DATA_SPRZEDAZY,
        "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", _NIP_NABYWCY,
        "--nazwa", "Kontrahent Testowy",
        "--adres-l1", "ul. Nabywcy 2",
        "--adres-l2", "80-002 Gdańsk",
        "--pozycja", "Sprzedaż używanej maszyny:1:szt:1000.00:23",
        "--jst", "nie", "--gv", "nie",
        "--tryb-vat", "vat",
        "--tryb", "offline",
        # Od 1.01.2027 tryb offline wymaga jawnego przypadku awaryjnego (art. 106nf, 106nh, 106ng ustawy o VAT).
        "--awaria", "niedostepnosc",
        "--termin", _TERMIN,
        *dodatkowe,
    ])


def test_zbycie_srodka_trwalego_spolki_w_zawieszeniu_wystawia_fakture(spolka_w_zawieszeniu: Path, capsys) -> None:
    """Z flagą faktura powstaje: spółka sprzedaje własny środek trwały w zawieszeniu. Bez przekazania flagi
    z CLI do `faktury.wystaw` ta sama komenda kończy się odmową, więc sam kod wyjścia 0 już to rozstrzyga."""
    kod = _wystaw(spolka_w_zawieszeniu, "--zbycie-srodka-trwalego")

    wydruk = capsys.readouterr().out
    assert kod == 0, wydruk
    assert "Wystawiono fakturę" in wydruk
    assert _ile(spolka_w_zawieszeniu, "faktura_sprzedazy") == 1
    assert _ile(spolka_w_zawieszeniu, "dekret") >= 1
    assert _ile(spolka_w_zawieszeniu, "rejestr_vat_sprzedaz") == 1


def test_sprzedaz_w_zawieszeniu_bez_flagi_odmawia_bez_zapisu(spolka_w_zawieszeniu: Path, capsys) -> None:
    """Bez flagi ta sama sprzedaż datowana w zawieszeniu odmawia przed numerem i wysyłką: komunikat
    wskazuje przepis (art. 25 ust. 2 pkt 3) i nic nie trafia do faktur, dekretów ani rejestru VAT."""
    kod = _wystaw(spolka_w_zawieszeniu)

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "przypada w zawieszeniu działalności" in wydruk
    assert "pkt 3" in wydruk
    assert _ile(spolka_w_zawieszeniu, "faktura_sprzedazy") == 0
    assert _ile(spolka_w_zawieszeniu, "dekret") == 0
    assert _ile(spolka_w_zawieszeniu, "rejestr_vat_sprzedaz") == 0
