"""Najstarszy okres: każdy moduł porównuje się od 1.01.2025, a komentarz o ryczałcie zostaje."""

import tomllib
from datetime import date
from pathlib import Path

PLIK = Path(__file__).resolve().parents[2] / "porownanie" / "najstarszy_okres.toml"
MODULY = {
    "rdzen",
    "pit",
    "ryczalt",
    "kpir",
    "vat",
    "faktury",
    "bank",
    "place",
    "zus",
    "ksiegi",
    "cit",
    "pcc",
    "ordynacja",
    "doradca",
}


def _dane() -> dict[str, object]:
    return tomllib.loads(PLIK.read_text(encoding="utf-8"))


def test_plik_ma_dokladnie_moduly_z_listy_zamknietej() -> None:
    assert set(_dane()) == MODULY


def test_kazdy_modul_startuje_pierwszego_stycznia_2025() -> None:
    assert set(_dane().values()) == {date(2025, 1, 1)}


def test_komentarz_o_ryczalcie_zostaje_w_pliku() -> None:
    tekst = PLIK.read_text(encoding="utf-8")

    assert "2025 dotyczy ewidencji i stawek, a rozliczenie wpłat i zeznanie zaczynają się w 2026" in tekst
