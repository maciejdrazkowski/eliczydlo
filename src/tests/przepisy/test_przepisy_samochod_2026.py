"""Limity kosztów samochodu PIT i CIT od 1.01.2026 wg DU/2026/1585 art. 4 ust. 1 pkt 2 i ust. 2 pkt 2.

Wartości lit. b i c nie zmieniły kwot (150 000 i 100 000 zł), zmienił się dzień wejścia w brzmienie,
więc test trzyma dzień 1.01.2026 bez przerwy w okresie i bez nakładania się wersji.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.przepisy.zbior import wczytaj

KLUCZE_2026 = (
    ("pit.samochod_limit_kat_b", Decimal("150000")),
    ("pit.samochod_limit_kat_c", Decimal("100000")),
    ("cit.samochod_limit_kat_b", Decimal("150000")),
    ("cit.samochod_limit_kat_c", Decimal("100000")),
)
DNI = (date(2026, 1, 1), date(2026, 2, 15), date(2026, 12, 15))


@pytest.mark.parametrize("klucz, wartosc", KLUCZE_2026)
@pytest.mark.parametrize("dzien", DNI)
def test_limit_samochodu_od_1_stycznia_2026(klucz: str, wartosc: Decimal, dzien: date) -> None:
    assert wczytaj().wartosc(klucz, dzien).wartosc == wartosc


@pytest.mark.parametrize("klucz, wartosc", KLUCZE_2026)
def test_limit_samochodu_bez_dziury_w_2026_i_2027(klucz: str, wartosc: Decimal) -> None:
    przepisy = wczytaj()
    dzien = date(2026, 1, 1)
    while dzien <= date(2027, 12, 31):
        # Dziura w wersjach rzuca wyjątek odmowy, więc pętla sama wykrywa brak wartości.
        assert przepisy.wartosc(klucz, dzien).wartosc == wartosc
        dzien += timedelta(days=1)


@pytest.mark.parametrize("klucz", [k for k, _ in KLUCZE_2026])
def test_limit_samochodu_ma_podstawe_w_du_2026_1585(klucz: str) -> None:
    wynik = wczytaj().wartosc(klucz, date(2026, 2, 15))
    assert any(p.eli == "DU/2026/1585" for p in wynik.podstawy)
