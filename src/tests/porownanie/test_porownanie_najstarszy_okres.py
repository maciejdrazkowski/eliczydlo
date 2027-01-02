"""Najstarszy okres: każdy moduł porównuje się od dnia ze swojego kroku, a komentarz o ryczalećcie zostaje."""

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


def test_start_modulow_z_krokow() -> None:
    # Faktury startują od obowiązku KSeF (1.02.2026, DU/2023/1598 art. 23), pozostałe moduly od 1.01.2025.
    assert _dane() == {
        "rdzen": date(2025, 1, 1),
        "pit": date(2025, 1, 1),
        "ryczalt": date(2025, 1, 1),
        "kpir": date(2025, 1, 1),
        "vat": date(2025, 1, 1),
        "faktury": date(2026, 2, 1),
        "bank": date(2025, 1, 1),
        "place": date(2025, 1, 1),
        "zus": date(2025, 1, 1),
        "ksiegi": date(2025, 1, 1),
        "cit": date(2025, 1, 1),
        "pcc": date(2025, 1, 1),
        "ordynacja": date(2025, 1, 1),
        "doradca": date(2025, 1, 1),
    }


def test_komentarz_o_ryczalcie_zostaje_w_pliku() -> None:
    tekst = PLIK.read_text(encoding="utf-8")

    assert "2025 dotyczy ewidencji i stawek, a rozliczenie wpłat i zeznanie zaczynają się w 2026" in tekst
