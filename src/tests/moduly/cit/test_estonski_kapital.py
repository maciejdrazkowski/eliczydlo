"""Pierwszy rok ryczałtu i kapitał własny: wartości z przykładów wpisane na stałe.

Wartości nie są wyliczane tą samą funkcją, żeby test nie liczył sam siebie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import DaneKapitalu, DanePierwszegoRoku, RokKapitalu
from eliczydlo.moduly.cit.reguly_estonski_kapital import WYBOR_ESTONSKI_KAPITAL, WYBOR_ESTONSKI_PIERWSZY_ROK
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)

# Wybór ocenia się na stan z 31.12.2026 r., czyli przed wejściem w życie zmian z 1.01.2027 r.
NA_DZIEN_WYBORU = date(2026, 12, 31)
# Stan kapitału liczy się na koniec 2028 r.
NA_DZIEN_KAPITALU = date(2028, 12, 31)


def _pierwszy_rok(dane: DanePierwszegoRoku, cechy: Cechy = SPOLKA_ESTONSKA) -> Obliczenie:
    return policz(
        WYBOR_ESTONSKI_PIERWSZY_ROK,
        dane,
        cechy=cechy,
        na_dzien=NA_DZIEN_WYBORU,
        przepisy=wczytaj_przepisy(),
    )


def _kapital(dane: DaneKapitalu, cechy: Cechy = SPOLKA_ESTONSKA) -> Obliczenie:
    return policz(WYBOR_ESTONSKI_KAPITAL, dane, cechy=cechy, na_dzien=NA_DZIEN_KAPITALU, przepisy=wczytaj_przepisy())


def _rok_obrotowy(
    pierwszy: date,
    poczatek: date,
    koniec: date,
    ksiegi: bool = True,
    sprawozdanie: bool = True,
    przekazane: date | None = None,
) -> DanePierwszegoRoku:
    return DanePierwszegoRoku(
        pierwszy_dzien=pierwszy,
        poczatek_roku_obrotowego=poczatek,
        koniec_roku_obrotowego=koniec,
        ksiegi_zamkniete_dzien_wczesniej=ksiegi,
        sprawozdanie_sporzadzone=sprawozdanie,
        sprawozdanie_przekazane_kas=przekazane,
    )


def _rok_kapitalu(
    koniec: date,
    na_ryczalcie: bool,
    wynik: int,
    wyplacono: int = 0,
    pokrycie_sprzed: int = 0,
    na_kapitaly: int = 0,
    strata_pokryta: int = 0,
) -> RokKapitalu:
    return RokKapitalu(
        koniec=koniec,
        na_ryczalcie=na_ryczalcie,
        wynik_netto=Decimal(wynik),
        wyplacono_wspolnikom=Decimal(wyplacono),
        pokrycie_strat_sprzed=Decimal(pokrycie_sprzed),
        pokrycie_innych_strat=Decimal(0),
        na_kapitaly=Decimal(na_kapitaly),
        strata_pokryta=Decimal(strata_pokryta),
    )


# Dwa lata sprzed ryczałtu i dwa lata ryczałtu, z pokryciem straty i zyskiem na kapitałach.
# Strata 8 000 zł jest pokryta w całości: 3 000 zł wcześniej i 5 000 zł z zysku 2027 r., więc niepokryte są 0 zł.
LATA_001 = (
    _rok_kapitalu(date(2025, 12, 31), False, -8000, strata_pokryta=8000),
    _rok_kapitalu(date(2026, 12, 31), False, 50000, wyplacono=10000, na_kapitaly=15000),
    _rok_kapitalu(date(2027, 12, 31), True, 80000, wyplacono=30000, pokrycie_sprzed=5000, na_kapitaly=20000),
    _rok_kapitalu(date(2028, 12, 31), True, -12000),
)
KAPITAL_001 = DaneKapitalu(lata=LATA_001, rozdysponowane_po_ryczalcie=Decimal(0))

WYNIK_001 = {
    "zyski_niepodzielone_sprzed": Decimal(25000),
    "zyski_na_kapitalach_sprzed": Decimal(15000),
    "straty_niepokryte_sprzed": Decimal(0),
    "zyski_niepodzielone_ryczaltu": Decimal(25000),
    "zyski_na_kapitalach_ryczaltu": Decimal(20000),
    "straty_niepokryte_ryczaltu": Decimal(12000),
    "dochod_z_zysku_netto": Decimal(45000),
}


def _kwoty(obliczenie: Obliczenie, klucze: tuple[str, ...]) -> dict[str, Decimal]:
    return {klucz: obliczenie.kwota(klucz).wartosc for klucz in klucze}


# Identyfikator to numer przykładu, a oczekiwane daty są wpisane na stałe, żeby test nie liczył sam siebie.
@pytest.mark.parametrize(
    ("dane", "od", "do"),
    [
        pytest.param(_rok_obrotowy(date(2027, 1, 1), date(2027, 1, 1), date(2027, 12, 31)),
                     date(2027, 1, 1), date(2027, 12, 31), id="001"),
        pytest.param(_rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31)),
                     date(2026, 12, 1), date(2026, 12, 31), id="002"),
        pytest.param(
            _rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31), sprawozdanie=False,
                          przekazane=date(2027, 1, 30)),
            date(2026, 12, 1), date(2026, 12, 31), id="003"),
        pytest.param(
            _rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31), sprawozdanie=False,
                          przekazane=date(2027, 1, 31)),
            date(2026, 12, 1), date(2026, 12, 31), id="004"),
    ],
)
def test_pierwszy_rok_z_przykladu(dane: DanePierwszegoRoku, od: date, do: date) -> None:
    obliczenie = _pierwszy_rok(dane)
    assert obliczenie.ustalenie("rok_od").wartosc == od
    assert obliczenie.ustalenie("rok_do").wartosc == do


@pytest.mark.parametrize(
    ("dane", "kod", "pole"),
    [
        pytest.param(
            _rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31), sprawozdanie=False,
                          przekazane=date(2027, 2, 1)),
            "cit.estonski_brak_sprawozdania", "sprawozdanie_sporzadzone", id="005"),
        pytest.param(
            _rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31), sprawozdanie=False),
            "cit.estonski_brak_sprawozdania", "sprawozdanie_sporzadzone", id="006"),
        pytest.param(
            _rok_obrotowy(date(2026, 12, 31), date(2026, 7, 1), date(2027, 6, 30)),
            "cit.estonski_brak_sprawozdania", "pierwszy_dzien", id="007"),
        pytest.param(
            _rok_obrotowy(date(2027, 1, 1), date(2026, 7, 1), date(2027, 6, 30)),
            "cit.estonski_tylko_od_poczatku_roku", "pierwszy_dzien", id="008"),
        pytest.param(
            _rok_obrotowy(date(2027, 1, 2), date(2026, 7, 1), date(2027, 6, 30)),
            "cit.estonski_tylko_od_poczatku_roku", "pierwszy_dzien", id="009"),
        pytest.param(
            _rok_obrotowy(date(2026, 12, 1), date(2026, 1, 1), date(2026, 12, 31), ksiegi=False),
            "cit.estonski_brak_sprawozdania", "ksiegi_zamkniete_dzien_wczesniej", id="010"),
    ],
)
def test_pierwszy_rok_odmowa_z_przykladu(dane: DanePierwszegoRoku, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _pierwszy_rok(dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def test_pierwszy_rok_jdg_i_spolka_cywilna_odmawiaja_jako_nie_podatnik() -> None:
    dane = _rok_obrotowy(date(2027, 1, 1), date(2027, 1, 1), date(2027, 12, 31))
    for cechy in (JDG, SPOLKA_CYWILNA):
        with pytest.raises(Odmowa) as blad:
            _pierwszy_rok(dane, cechy)
        assert blad.value.kod == "cit.nie_podatnik"


def test_kapital_001_wszystkie_klucze_z_przykladu() -> None:
    obliczenie = _kapital(KAPITAL_001)
    assert _kwoty(obliczenie, tuple(WYNIK_001)) == WYNIK_001


# Wypłata równa zyskowi nie zostawia nic do rozdysponowania, więc wszystkie kwoty wychodzą zerem.
WYNIK_002 = {
    "zyski_niepodzielone_sprzed": Decimal(0),
    "zyski_na_kapitalach_sprzed": Decimal(0),
    "straty_niepokryte_sprzed": Decimal(0),
    "zyski_niepodzielone_ryczaltu": Decimal(0),
    "zyski_na_kapitalach_ryczaltu": Decimal(0),
    "straty_niepokryte_ryczaltu": Decimal(0),
    "dochod_z_zysku_netto": Decimal(0),
}

# Jeden złoty zysku po wypłacie zostaje niepodzielony i jest dochodem z zysku netto.
WYNIK_004 = {**WYNIK_002, "zyski_niepodzielone_ryczaltu": Decimal(1), "dochod_z_zysku_netto": Decimal(1)}


@pytest.mark.parametrize(
    ("dane", "oczekiwane"),
    [
        pytest.param(
            DaneKapitalu(lata=LATA_001, rozdysponowane_po_ryczalcie=Decimal(10000)),
            {**WYNIK_001, "zyski_niepodzielone_ryczaltu": Decimal(15000)},
            id="005",
        ),
        pytest.param(
            DaneKapitalu(lata=(_rok_kapitalu(date(2027, 12, 31), True, 80000, wyplacono=80000),),
                         rozdysponowane_po_ryczalcie=Decimal(0)),
            WYNIK_002,
            id="002",
        ),
        pytest.param(
            DaneKapitalu(lata=(_rok_kapitalu(date(2027, 12, 31), True, 80000, wyplacono=79999),),
                         rozdysponowane_po_ryczalcie=Decimal(0)),
            WYNIK_004,
            id="004",
        ),
    ],
)
def test_kapital_z_przykladu(dane: DaneKapitalu, oczekiwane: dict[str, Decimal]) -> None:
    obliczenie = _kapital(dane)
    assert _kwoty(obliczenie, tuple(oczekiwane)) == oczekiwane


def test_kapital_003_wyplata_ponad_zysk_to_odmowa_z_polem_wyplaty() -> None:
    dane = DaneKapitalu(lata=(_rok_kapitalu(date(2027, 12, 31), True, 80000, wyplacono=80001),),
                        rozdysponowane_po_ryczalcie=Decimal(0))
    with pytest.raises(Odmowa) as blad:
        _kapital(dane)
    assert blad.value.kod == "cit.estonski_podzial_ponad_zysk"
    assert blad.value.pole == "lata.0.wyplacono_wspolnikom"


def test_kapital_jdg_i_spolka_cywilna_odmawiaja_jako_nie_podatnik() -> None:
    for cechy in (JDG, SPOLKA_CYWILNA):
        with pytest.raises(Odmowa) as blad:
            _kapital(KAPITAL_001, cechy)
        assert blad.value.kod == "cit.nie_podatnik"
