"""Przykłady 001 do 007 i 001 do 005 z opisu obowiązku przesłania księgi i granicy błędów (N03-1-1).

Wartości są przepisane z przykładów kroku, a przepisy czytane z tekstów w `przepisy/`. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_obowiazek import DaneBledow, DaneObowiazkuJpk
from eliczydlo.moduly.kpir.reguly_obowiazek import WYBOR_BLEDOW, WYBOR_OBOWIAZEK
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

KLUCZ_TERMINU = "kpir.termin_jpk_rocznego"

JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)
JDG_KSIEGI = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA_KPIR = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)


def _obowiazek(cechy: Cechy, poczatek_roku: date, na_dzien: date, jpk_v7m: bool) -> Obliczenie:
    dane = DaneObowiazkuJpk(poczatek_roku=poczatek_roku, jpk_v7m=jpk_v7m)
    return policz(WYBOR_OBOWIAZEK, dane, cechy=cechy, na_dzien=na_dzien, przepisy=PRZEPISY)


def _bledy(przychod: str, bledy: str, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    dane = DaneBledow(przychod_ksiegi=Decimal(przychod), bledy=Decimal(bledy))
    return policz(WYBOR_BLEDOW, dane, cechy=cechy, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)


def _obowiazkowe(o: Obliczenie) -> bool | None:
    wartosc = o.ustalenie("obowiazek").wartosc
    return wartosc if isinstance(wartosc, bool) else None


def test_obowiazek_001_miesieczny_jpk_2026_daje_termin_30_04_2027() -> None:
    o = _obowiazek(JDG_KPIR, date(2026, 1, 1), date(2026, 12, 31), jpk_v7m=True)
    assert _obowiazkowe(o) is True
    assert o.ustalenie("koniec_roku").wartosc == date(2026, 12, 31)
    termin = o.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2027, 4, 30)
    assert termin.dzien_ustawowy == date(2027, 4, 30)


def test_obowiazek_002_pozostali_w_2026_nie_maja_obowiazku() -> None:
    o = _obowiazek(JDG_KPIR, date(2026, 1, 1), date(2026, 12, 31), jpk_v7m=False)
    assert _obowiazkowe(o) is False
    assert o.termin(KLUCZ_TERMINU) is None


def test_obowiazek_003_pozostali_w_2027_termin_przesuniety_na_wtorek_2_05_2028() -> None:
    o = _obowiazek(JDG_KPIR, date(2027, 1, 1), date(2027, 12, 31), jpk_v7m=False)
    assert _obowiazkowe(o) is True
    termin = o.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2028, 5, 2)
    assert termin.dzien_ustawowy == date(2028, 4, 30)


def test_obowiazek_004_rok_przed_startem_przepisu_nie_ma_obowiazku() -> None:
    o = _obowiazek(JDG_KPIR, date(2025, 1, 1), date(2026, 12, 31), jpk_v7m=True)
    assert _obowiazkowe(o) is False


def test_obowiazek_005_firma_na_ryczalcie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _obowiazek(JDG_RYCZALT, date(2026, 1, 1), date(2026, 12, 31), jpk_v7m=True)
    assert wyjatek.value.kod == "kpir.firma_na_ryczalcie"


def test_obowiazek_006_firma_na_ksiegach_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _obowiazek(JDG_KSIEGI, date(2026, 1, 1), date(2026, 12, 31), jpk_v7m=True)
    assert wyjatek.value.kod == "kpir.firma_na_ksiegach"


def test_obowiazek_007_spolka_cywilna_w_2027_termin_2_05_2028() -> None:
    o = _obowiazek(SPOLKA_CYWILNA_KPIR, date(2027, 1, 1), date(2027, 12, 31), jpk_v7m=True)
    assert _obowiazkowe(o) is True
    termin = o.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2028, 5, 2)


def test_bledy_001_ponizej_granicy_sa_w_granicy() -> None:
    o = _bledy("200000.00", "999.99")
    assert o.kwota("granica").wartosc == Decimal("1000")
    assert o.ustalenie("w_granicy").wartosc is True


def test_bledy_002_rowne_granicy_sa_w_granicy() -> None:
    o = _bledy("200000.00", "1000.00")
    assert o.ustalenie("w_granicy").wartosc is True


def test_bledy_003_powyzej_granicy_nie_sa_w_granicy() -> None:
    o = _bledy("200000.00", "1000.01")
    assert o.ustalenie("w_granicy").wartosc is False


def test_bledy_004_firma_na_ryczalcie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _bledy("200000.00", "999.99", JDG_RYCZALT)
    assert wyjatek.value.kod == "kpir.firma_na_ryczalcie"


def test_bledy_005_firma_na_ksiegach_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _bledy("200000.00", "999.99", JDG_KSIEGI)
    assert wyjatek.value.kod == "kpir.firma_na_ksiegach"
