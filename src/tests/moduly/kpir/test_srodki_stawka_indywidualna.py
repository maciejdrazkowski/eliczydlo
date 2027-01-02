"""Stawka indywidualna (N03-2-4, art. 22j ust. 1 do 4): wartości z przykładów stawka_indywidualna 001 do 028."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_srodki import DaneStawkiIndywidualnej, RodzajIndywidualny
from eliczydlo.moduly.kpir.reguly_srodki_stawka import WYBOR_STAWKI_INDYWIDUALNEJ
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
WPROWADZENIE = date(2026, 3, 10)


def _dane(
    rodzaj: RodzajIndywidualny = RodzajIndywidualny.RUCHOMOSC,
    *,
    wartosc: str = "24999.00",
    okres: int = 24,
    uzywany: int | None = None,
    wydatki: str | None = None,
    oddano: date | None = None,
    wprowadzenie: date = WPROWADZENIE,
    pierwszy_raz: bool = True,
) -> DaneStawkiIndywidualnej:
    return DaneStawkiIndywidualnej(
        rodzaj=rodzaj,
        pierwszy_raz=pierwszy_raz,
        uzywany_miesiecy=uzywany,
        wydatki_na_ulepszenie=None if wydatki is None else Decimal(wydatki),
        wartosc_poczatkowa=Decimal(wartosc),
        oddano_pierwszy_raz=oddano,
        data_wprowadzenia=wprowadzenie,
        okres_miesiecy=okres,
    )


def _licz(dane: DaneStawkiIndywidualnej, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(WYBOR_STAWKI_INDYWIDUALNEJ, dane, cechy=cechy, na_dzien=dane.data_wprowadzenia, przepisy=PRZEPISY)


def test_stawka_001_ruchomosc_24999_okres_24_uzywana_6_miesiecy() -> None:
    assert _licz(_dane(wartosc="24999.00", okres=24, uzywany=6)).kwota("stawka").wartosc == Decimal("0.5")


def test_stawka_002_rowno_25000_miesci_sie_w_progu_24_miesiace() -> None:
    assert _licz(_dane(wartosc="25000.00", okres=24, uzywany=6)).kwota("stawka").wartosc == Decimal("0.5")


def test_stawka_003_25001_okres_36_daje_dwanascie_przez_trzydziesci_szesc() -> None:
    wynik = _licz(_dane(wartosc="25001.00", okres=36, uzywany=6))
    assert wynik.kwota("stawka").wartosc == Decimal(12) / Decimal(36)


def test_stawka_004_49999_okres_36_jak_003() -> None:
    assert _licz(_dane(wartosc="49999.00", okres=36, uzywany=6)).kwota("stawka").wartosc == Decimal(12) / Decimal(36)


def test_stawka_005_50000_okres_36_jak_003() -> None:
    assert _licz(_dane(wartosc="50000.00", okres=36, uzywany=6)).kwota("stawka").wartosc == Decimal(12) / Decimal(36)


def test_stawka_006_50001_okres_60_daje_0_2() -> None:
    assert _licz(_dane(wartosc="50001.00", okres=60, uzywany=6)).kwota("stawka").wartosc == Decimal("0.2")


def test_stawka_007_transport_uzywany_7_miesiecy_okres_30_daje_0_4() -> None:
    dane = _dane(RodzajIndywidualny.TRANSPORT, wartosc="80000.00", okres=30, uzywany=7)
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.4")


def test_stawka_008_transport_okres_29_jest_za_krotki() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(RodzajIndywidualny.TRANSPORT, wartosc="80000.00", okres=29, uzywany=7))
    assert blad.value.kod == "kpir.okres_za_krotki"


def test_stawka_009_transport_okres_31_jest_dozwolony() -> None:
    dane = _dane(RodzajIndywidualny.TRANSPORT, wartosc="80000.00", okres=31, uzywany=7)
    assert _licz(dane).kwota("stawka").wartosc == Decimal(12) / Decimal(31)


def test_stawka_010_budynek_krotki_uzywany_60_okres_36_daje_jedna_trzecia() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK_KROTKI, wartosc="100000.00", okres=36, uzywany=60)
    assert _licz(dane).kwota("stawka").wartosc == Decimal(12) / Decimal(36)


def test_stawka_011_budynek_uzywany_61_okres_120_daje_0_1() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK, wartosc="100000.00", okres=120, uzywany=61)
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_012_budynek_uzywany_59_bez_ulepszenia_odmowa_warunkow() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(RodzajIndywidualny.BUDYNEK, wartosc="100000.00", okres=120, uzywany=59))
    assert blad.value.kod == "kpir.indywidualna_warunki"


def test_stawka_013_budynek_ulepszony_rowno_30_procent_spelnia_warunek() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK, wartosc="100000.00", okres=120, wydatki="30000.00")
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_014_budynek_ulepszony_29999_odmowa_warunkow() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK, wartosc="100000.00", okres=120, wydatki="29999.00")
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == "kpir.indywidualna_warunki"


def test_stawka_015_budynek_ulepszony_30001_spelnia_warunek() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK, wartosc="100000.00", okres=120, wydatki="30001.00")
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_016_ruchomosc_ulepszona_rowno_20_procent_spelnia_warunek() -> None:
    dane = _dane(wartosc="20000.00", okres=24, uzywany=5, wydatki="4000.00")
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.5")


def test_stawka_017_ruchomosc_ulepszona_3999_odmowa_warunkow() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(wartosc="20000.00", okres=24, uzywany=5, wydatki="3999.00"))
    assert blad.value.kod == "kpir.indywidualna_warunki"


def test_stawka_018_ruchomosc_ulepszona_4001_spelnia_warunek() -> None:
    dane = _dane(wartosc="20000.00", okres=24, uzywany=5, wydatki="4001.00")
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.5")


def test_stawka_019_budynek_niemieszkalny_15_pelnych_lat_daje_25_lat_0_04() -> None:
    dane = _dane(
        RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY, wartosc="10000.00", okres=300, uzywany=120,
        oddano=date(2010, 6, 15), wprowadzenie=date(2026, 3, 1),
    )
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.04")


def test_stawka_020_budynek_niemieszkalny_36_pelnych_lat_minimum_10_lat() -> None:
    dane = _dane(
        RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY, wartosc="10000.00", okres=120, uzywany=120,
        oddano=date(1990, 3, 1), wprowadzenie=date(2026, 3, 1),
    )
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_021_budynek_niemieszkalny_30_pelnych_lat_minimum_10_lat() -> None:
    dane = _dane(
        RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY, wartosc="10000.00", okres=120, uzywany=120,
        oddano=date(1996, 3, 1), wprowadzenie=date(2026, 3, 1),
    )
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_022_dzien_przed_rocznica_liczy_29_pelnych_lat() -> None:
    dane = _dane(
        RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY, wartosc="10000.00", okres=132, uzywany=120,
        oddano=date(1996, 3, 2), wprowadzenie=date(2026, 3, 1),
    )
    assert _licz(dane).kwota("stawka").wartosc == Decimal(12) / Decimal(132)


def test_stawka_023_budynek_niemieszkalny_bez_daty_odmowa() -> None:
    dane = _dane(RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY, wartosc="10000.00", okres=120, uzywany=120)
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == "kpir.indywidualna_brak_daty"


def test_stawka_024_inwestycja_w_obcym_budynku_bez_uzywania_daje_0_1() -> None:
    dane = _dane(RodzajIndywidualny.INWESTYCJA_BUDYNEK, wartosc="100000.00", okres=120)
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.1")


def test_stawka_025_inwestycja_ruchomosci_okres_36_daje_jedna_trzecia() -> None:
    dane = _dane(RodzajIndywidualny.INWESTYCJA_RUCHOMOSC, wartosc="30000.00", okres=36)
    assert _licz(dane).kwota("stawka").wartosc == Decimal(12) / Decimal(36)


def test_stawka_026_inwestycja_transportu_okres_30_daje_0_4() -> None:
    dane = _dane(RodzajIndywidualny.INWESTYCJA_TRANSPORT, wartosc="80000.00", okres=30)
    assert _licz(dane).kwota("stawka").wartosc == Decimal("0.4")


def test_stawka_027_drugie_wprowadzenie_odmowa_pierwszego_raz() -> None:
    dane = _dane(wartosc="24999.00", okres=24, uzywany=6, pierwszy_raz=False)
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == "kpir.indywidualna_nie_pierwszy"


def test_stawka_028_spolka_z_oo_liczy_wedlug_cit_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(wartosc="24999.00", okres=24, uzywany=6), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "kpir.spolka_cit"
