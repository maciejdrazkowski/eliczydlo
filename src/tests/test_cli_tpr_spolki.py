"""Informacja TPR w `rozliczenie skrzynka`: spółka dostaje termin za okres obrotowy
ze sprzedażą z podmiotem powiązanym, a JDG zostaje przy roku podatkowym.

Dowodem jest wyjście polecenia po przejściu przez `main(argv)`, tą samą drogą,
którą uruchamia człowiek. Sprzedaż z TP wstawia się wprost do rejestru VAT
(`rejestr_vat_sprzedaz.tp`), bo zapis faktury z TP wymaga KSeF.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_DZIS_SPOLKI = date(2028, 1, 10)
_DZIS_JDG = date(2026, 10, 27)
_TEKST_TPR_SPOLKI = "Informacja TPR za okres obrotowy „2027”"
_TEKST_BRAKU_TPR = "Informacja TPR: sprzedaż z podmiotem powiązanym poza okresem obrotowym"


def _podmiot(katalog: Path, forma: str, data_rozpoczecia: date) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna=forma,
    )
    return wynik.plik_config


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    plik = _podmiot(tmp_path / "spolka", "sp_zoo", date(2027, 1, 1))
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz", "--nazwa", "2027",
                 "--od", "2027-01-01", "--do", "2027-12-31"]) == 0
    return plik


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    return _podmiot(tmp_path / "jdg", "jdg", date(2026, 1, 1))


def _sprzedaz_z_tp(plik: Path, okres: str, tp: int = 1) -> None:
    """Jedna faktura sprzedaży w rejestrze VAT z dniem 15. miesiąca `okres`."""
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        rok = int(okres[:4])
        nr = conn.execute(
            "SELECT COUNT(*) + 1 FROM faktura_sprzedazy WHERE seria = 'FV' AND rok = ?", (rok,)
        ).fetchone()[0]
        numer = f"FV/{rok}/{nr}"
        fid = conn.execute(
            "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria) VALUES (?, ?, ?, 'FV')",
            (numer, rok, nr),
        ).lastrowid
        conn.execute(
            "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
            "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, tp) "
            "VALUES (?, ?, '1111111111', 'Nabywca', ?, ?, ?)",
            (okres, fid, numer, f"{okres}-15", tp),
        )
        conn.commit()
    finally:
        conn.close()


def _skrzynka(plik: Path, dzis: date, capsys: pytest.CaptureFixture[str]) -> str:
    assert main(["--config", str(plik), "rozliczenie", "skrzynka", "--na-dzien", dzis.isoformat()]) == 0
    return capsys.readouterr().out


def test_spolka_ze_sprzedaza_tp_ma_termin_tpr_za_okres_obrotowy(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Okres 2027 kalendarzowy, sprzedaż z TP w marcu: termin 30.11.2028 (czwartek)."""
    _sprzedaz_z_tp(spolka, "2027-03")

    wyjscie = _skrzynka(spolka, _DZIS_SPOLKI, capsys)

    assert _TEKST_TPR_SPOLKI in wyjscie
    assert "termin:  30.11.2028" in wyjscie
    assert "przekroczono progi dokumentacyjne (art. 11k ust. 2 i 2a" in wyjscie
    assert "Program nie wytwarza tego pliku" in wyjscie


def test_spolka_bez_sprzedazy_tp_nie_ma_pozycji_tpr(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _sprzedaz_z_tp(spolka, "2027-03", tp=0)

    wyjscie = _skrzynka(spolka, _DZIS_SPOLKI, capsys)

    assert "Informacja TPR" not in wyjscie
    assert _TEKST_BRAKU_TPR not in wyjscie


def test_spolka_sprzedaz_tp_poza_okresem_pokazuje_brak_z_data(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sprzedaż z TP z marca 2026, a okres obrotowy to tylko 2027: termin nie istnieje,
    skrzynka mówi to wprost zamiast milczeć."""
    _sprzedaz_z_tp(spolka, "2026-03")

    wyjscie = _skrzynka(spolka, _DZIS_SPOLKI, capsys)

    assert _TEKST_BRAKU_TPR in wyjscie
    assert "z dnia 15.03.2026" in wyjscie
    assert _TEKST_TPR_SPOLKI not in wyjscie


def test_jdg_ze_sprzedaza_tp_zostaje_przy_roku_podatkowym(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Tor JDG bez zmian: rok 2026 ze znacznikiem TP daje 30.11.2027, bez okresu obrotowego."""
    _sprzedaz_z_tp(jdg, "2026-03")

    wyjscie = _skrzynka(jdg, _DZIS_JDG, capsys)

    assert "Informacja TPR za 2026 r." in wyjscie
    assert "termin:  30.11.2027" in wyjscie
    assert "okres obrotowy" not in wyjscie
