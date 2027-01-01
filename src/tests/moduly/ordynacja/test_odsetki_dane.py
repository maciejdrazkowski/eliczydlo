"""Dane odsetek w `przepisy/dane`: stawka z obwieszczeń, dni roku i mnożniki z ustawy.

Stopy lombardowe NBP są stałą w teście. Każda stawka w danych ma być równa większej z wartości: 2 × stopa lombardowa + 2 punkty procentowe oraz 8 %.
"""

from __future__ import annotations

import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

DANE = Path(__file__).resolve().parents[3] / "eliczydlo" / "przepisy" / "dane"

# Stopy lombardowe NBP w procentach, po jednej na każde okno stawki od 5.10.2023.
STOPY_LOMBARDOWE = (
    Decimal("6.25"),
    Decimal("5.75"),
    Decimal("5.50"),
    Decimal("5.25"),
    Decimal("5.00"),
    Decimal("4.75"),
    Decimal("4.50"),
    Decimal("4.25"),
)


def _fakt(plik: str, klucz: str) -> dict[str, Any]:
    dane = tomllib.loads((DANE / plik).read_text(encoding="utf-8"))
    for fakt in dane["fakt"]:
        if fakt["klucz"] == klucz:
            return fakt
    raise AssertionError(f"Brak faktu {klucz} w {plik}.")


def test_stawka_odsetek_to_wieksza_z_dwa_lombard_plus_dwa_i_osiem_procent() -> None:
    wersje = _fakt("rdzen.toml", "rdzen.stawka_odsetek_zwloki")["wersja"]
    assert len(wersje) == len(STOPY_LOMBARDOWE)
    for wersja, lombard in zip(wersje, STOPY_LOMBARDOWE, strict=True):
        oczekiwana = max(2 * lombard / 100 + Decimal("0.02"), Decimal("0.08"))
        assert Decimal(wersja["wartosc"]) == oczekiwana


def test_okna_stawki_zaczynaja_sie_w_dniu_zmiany_stopy_lombardowej() -> None:
    wersje = _fakt("rdzen.toml", "rdzen.stawka_odsetek_zwloki")["wersja"]
    assert [wersja["od"] for wersja in wersje] == [
        date(2023, 10, 5),
        date(2025, 5, 8),
        date(2025, 7, 3),
        date(2025, 9, 4),
        date(2025, 10, 9),
        date(2025, 11, 6),
        date(2025, 12, 4),
        date(2026, 3, 5),
    ]


def test_ostatnia_wersja_stawki_nie_ma_konca_bo_koniec_ogloszy_osobny_akt() -> None:
    wersje = _fakt("rdzen.toml", "rdzen.stawka_odsetek_zwloki")["wersja"]
    assert "do" not in wersje[-1]
    assert wersje[-1]["koniec_zalezy_od"]["fraza"] == "stawki odsetek za zwłokę od zaległości podatkowych"


def test_dni_roku_odsetek_to_365() -> None:
    fakt = _fakt("rdzen.toml", "rdzen.dni_roku_odsetek")
    assert fakt["jednostka"] == "DNI"
    assert fakt["wersja"][0]["wartosc"] == "365"


def test_oplata_za_polecenie_2_90_od_1_stycznia_2025() -> None:
    wersja = _fakt("ordynacja.toml", "ordynacja.oplata_za_polecenie")["wersja"][0]
    assert wersja["od"] == date(2025, 1, 1)
    assert wersja["wartosc"] == "2.90"


def test_krotnosc_oplaty_i_udzialy_stawek_z_ustawy() -> None:
    assert _fakt("ordynacja.toml", "ordynacja.odsetki_krotnosc_oplaty")["wersja"][0]["wartosc"] == "3"
    assert _fakt("ordynacja.toml", "ordynacja.stawka_obnizona_udzial")["wersja"][0]["wartosc"] == "0.5"
    assert _fakt("ordynacja.toml", "ordynacja.stawka_podwyzszona_udzial")["wersja"][0]["wartosc"] == "1.5"
