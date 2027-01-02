"""Skróty pozycji i wyciągów: powtórka w jednym pliku dostaje przyrostek `|n`, a tożsamość wyciągu zależy od salda."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.bank.skrot import skrot_pozycji, skrot_wyciagu

_RACHUNEK = "96123456780000000000000001"


def _sha(tekst: str) -> str:
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()


def test_pierwsze_wystapienie_pozycji_nie_ma_przyrostka() -> None:
    skrot = skrot_pozycji(
        _RACHUNEK,
        date(2026, 11, 3),
        None,
        Decimal("-5"),
        Decimal("995"),
        "Oplata",
        None,
        None,
        1,
    )
    assert skrot == _sha(f"{_RACHUNEK}|2026-11-03||-5.00|995.00|Oplata||")


def test_drugie_wystapienie_pozycji_ma_przyrostek_dwa() -> None:
    # Przykład 5-17: operacje -5,00, +5,00 i -5,00 dają pierwszej i trzeciej to samo saldo 995,00.
    skrot = skrot_pozycji(
        _RACHUNEK,
        date(2026, 11, 3),
        None,
        Decimal("-5"),
        Decimal("995"),
        "Oplata",
        None,
        None,
        2,
    )
    assert skrot == _sha(f"{_RACHUNEK}|2026-11-03||-5.00|995.00|Oplata|||2")


def test_pierwsze_i_trzecie_wystapienie_roznia_sie_skrotem() -> None:
    pierwsza = skrot_pozycji(_RACHUNEK, date(2026, 11, 3), None, Decimal("-5"), Decimal("995"), "Oplata", None, None, 1)
    trzecia = skrot_pozycji(_RACHUNEK, date(2026, 11, 3), None, Decimal("-5"), Decimal("995"), "Oplata", None, None, 2)
    assert pierwsza != trzecia


def test_bialy_znak_w_opisie_nie_zmienia_skrotu() -> None:
    zwykly = skrot_pozycji(_RACHUNEK, date(2026, 11, 3), None, Decimal("-5"), None, "Oplata za", None, None, 1)
    z_odstepami = skrot_pozycji(_RACHUNEK, date(2026, 11, 3), None, Decimal("-5"), None, "Oplata  za", None, None, 1)
    assert zwykly == z_odstepami


def test_wyciag_z_saldem_otwarcia_liczy_sie_z_pol_mt940() -> None:
    skrot = skrot_wyciagu(
        _RACHUNEK,
        "WYC1",
        date(2026, 11, 1),
        Decimal("1000"),
        date(2026, 11, 3),
        Decimal("750"),
        (),
    )
    assert skrot == _sha(f"mt940|{_RACHUNEK}|WYC1|2026-11-01|1000.00|2026-11-03|750.00")


def test_wyciag_bez_salda_otwarcia_liczy_sie_z_pozycji() -> None:
    skrot = skrot_wyciagu(_RACHUNEK, None, None, None, None, None, ("a1", "b2"))
    assert skrot == _sha(f"csv|{_RACHUNEK}|a1|b2")
