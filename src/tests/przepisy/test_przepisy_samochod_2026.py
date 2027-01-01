"""Limity kosztów samochodu PIT i CIT od 1.01.2026 (decyzje 176, 197).

kat_b i kat_c: DU/2026/1585 art. 4 ust. 1 pkt 2 (PIT) i ust. 2 pkt 2 (CIT), wartości 150 000 i 100 000 zł.
kat_a: tekst jednolity DU/2025/163 (PIT) i DU/2025/278 (CIT), lit. a 225 000 zł bez zmiany do 31.03.2026.
kat_c_przed_2026: DU/2021/2269 art. 41 pkt 4 i art. 30, dotychczasowe brzmienie lit. b 150 000 zł.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.przepisy.zbior import wczytaj

KLUCZE_2026 = (
    ("pit.samochod_limit_kat_a", Decimal("225000")),
    ("pit.samochod_limit_kat_b", Decimal("150000")),
    ("pit.samochod_limit_kat_c", Decimal("100000")),
    ("pit.samochod_limit_kat_c_przed_2026", Decimal("150000")),
    ("cit.samochod_limit_kat_a", Decimal("225000")),
    ("cit.samochod_limit_kat_b", Decimal("150000")),
    ("cit.samochod_limit_kat_c", Decimal("100000")),
    ("cit.samochod_limit_kat_c_przed_2026", Decimal("150000")),
)
DNI = (date(2026, 1, 1), date(2026, 2, 15), date(2026, 3, 31), date(2026, 12, 15))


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


def test_kat_c_przed_2026_ma_podstawe_w_du_2021_2269() -> None:
    for klucz in ("pit.samochod_limit_kat_c_przed_2026", "cit.samochod_limit_kat_c_przed_2026"):
        wynik = wczytaj().wartosc(klucz, date(2026, 2, 15))
        assert any(p.eli == "DU/2021/2269" for p in wynik.podstawy)


@pytest.mark.parametrize("klucz", ["pit.samochod_limit_kat_b", "pit.samochod_limit_kat_c", "cit.samochod_limit_kat_b", "cit.samochod_limit_kat_c"])
def test_kat_b_i_c_maja_podstawe_w_du_2026_1585(klucz: str) -> None:
    wynik = wczytaj().wartosc(klucz, date(2026, 2, 15))
    assert any(p.eli == "DU/2026/1585" for p in wynik.podstawy)
