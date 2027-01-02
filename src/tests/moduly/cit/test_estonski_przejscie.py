"""Przejście na ryczałt, strata z lat przed ryczałtem i skutki wyjścia z ryczałtu wobec przykładowych danych.

Oczekiwane wartości są wpisane na stałe z przykładów, nie wyliczane tą samą funkcją.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import (
    DanePoWyjsciu,
    DanePrzejscia,
    DaneStratyPrzedRyczaltem,
    DaneZaplatyPrzejscia,
    KwotyPrzejscia,
    Przeksztalcenie,
    SkladnikPrzeksztalcenia,
)
from eliczydlo.moduly.cit.reguly_estonski_przejscie import (
    WYBOR_PO_WYJSCIU,
    WYBOR_PRZEJSCIE,
    WYBOR_STRATA_PRZED_RYCZALTEM,
    WYBOR_ZAPLATA_PRZEJSCIA,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

NA_31_12_2026 = date(2026, 12, 31)
NA_31_12_2030 = date(2030, 12, 31)

# Pięć kluczy źródła w kolejności z tabeli przykładów: cztery pozycje i dochód z nich.
KLUCZE_ZRODLA = ("przychody_bilansowe", "przychody_z_kosztow", "koszty_z_przychodow", "koszty_bilansowe", "dochod")
ZRODLO_ZERO = ("0", "0", "0", "0", "0")


def _liczy[D](wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


def _kwoty(
    przychody_bilansowe: str, koszty_podatkowe: str, przychody_podatkowe: str, koszty_bilansowe: str
) -> KwotyPrzejscia:
    return KwotyPrzejscia(
        Decimal(przychody_bilansowe),
        Decimal(koszty_podatkowe),
        Decimal(przychody_podatkowe),
        Decimal(koszty_bilansowe),
    )


ZERA = _kwoty("0", "0", "0", "0")


def _przejscie(
    inne: KwotyPrzejscia,
    *,
    kapitalowe: KwotyPrzejscia = ZERA,
    przeksztalcenie: Przeksztalcenie = Przeksztalcenie.BRAK,
    skladniki: tuple[SkladnikPrzeksztalcenia, ...] = (),
) -> DanePrzejscia:
    return DanePrzejscia(
        kapitalowe=kapitalowe, inne=inne, przeksztalcenie=przeksztalcenie, skladniki=skladniki
    )


def _liczby(**wartosci: str) -> dict[str, Decimal]:
    return {klucz: Decimal(wartosc) for klucz, wartosc in wartosci.items()}


def _oczekiwane_przejscie(
    kapitalowe: tuple[str, ...], inne: tuple[str, ...], **reszta: str
) -> dict[str, Decimal]:
    wynik: dict[str, Decimal] = {}
    for zrodlo, wartosci in (("kapitalowe", kapitalowe), ("inne", inne)):
        for klucz, wartosc in zip(KLUCZE_ZRODLA, wartosci, strict=True):
            wynik[f"{klucz}_{zrodlo}"] = Decimal(wartosc)
    wynik.update({klucz: Decimal(wartosc) for klucz, wartosc in reszta.items()})
    return wynik


def _skladnik(bilansowa: str, podatkowa: str) -> SkladnikPrzeksztalcenia:
    return SkladnikPrzeksztalcenia(Decimal(bilansowa), Decimal(podatkowa))


PRZEJSCIE_PRZYKLADY = [
    pytest.param(
        _przejscie(_kwoty("5000", "3000", "1000", "2000")),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("5000", "3000", "1000", "2000", "5000"),
            dochod="5000",
            podstawa="5000",
            podatek="950",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="001",
    ),
    pytest.param(
        _przejscie(_kwoty("1000", "0", "2000", "0")),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("1000", "0", "2000", "0", "0"),
            dochod="0",
            podstawa="0",
            podatek="0",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="002",
    ),
    pytest.param(
        _przejscie(
            ZERA,
            przeksztalcenie=Przeksztalcenie.SPOLKI,
            skladniki=(_skladnik("100000", "60000"), _skladnik("50000", "70000")),
        ),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ZRODLO_ZERO,
            dochod="0",
            podstawa="0",
            podatek="0",
            dochod_z_przeksztalcenia="40000",
            podatek_od_przeksztalcenia="7600",
        ),
        id="003",
    ),
    pytest.param(
        _przejscie(
            _kwoty("3000", "0", "0", "0"),
            przeksztalcenie=Przeksztalcenie.JDG_LUB_SPOLKI_OSOBOWEJ,
            skladniki=(_skladnik("10000", "0"),),
        ),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("3000", "0", "0", "0", "3000"),
            dochod="3000",
            podstawa="3000",
            podatek="570",
            dochod_z_przeksztalcenia="10000",
            podatek_od_przeksztalcenia="1900",
        ),
        id="004",
    ),
    pytest.param(
        _przejscie(_kwoty("150.49", "0", "0", "0")),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("150.49", "0", "0", "0", "150.49"),
            dochod="150.49",
            podstawa="150",
            podatek="29",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="005",
    ),
    pytest.param(
        _przejscie(_kwoty("160.50", "0", "0", "0")),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("160.50", "0", "0", "0", "160.50"),
            dochod="160.50",
            podstawa="161",
            podatek="31",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="006",
    ),
    pytest.param(
        _przejscie(_kwoty("160.00", "0", "0", "0")),
        _oczekiwane_przejscie(
            ZRODLO_ZERO,
            ("160.00", "0", "0", "0", "160.00"),
            dochod="160.00",
            podstawa="160",
            podatek="30",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="007",
    ),
    pytest.param(
        _przejscie(_kwoty("10000", "0", "0", "0"), kapitalowe=_kwoty("1000", "0", "3000", "0")),
        _oczekiwane_przejscie(
            ("1000", "0", "3000", "0", "0"),
            ("10000", "0", "0", "0", "10000"),
            dochod="10000",
            podstawa="10000",
            podatek="1900",
            dochod_z_przeksztalcenia="0",
            podatek_od_przeksztalcenia="0",
        ),
        id="009",
    ),
]


@pytest.mark.parametrize(("dane", "oczekiwane"), PRZEJSCIE_PRZYKLADY)
def test_przejscie_wartosci_z_przykladow(dane: DanePrzejscia, oczekiwane: dict[str, Decimal]) -> None:
    wynik = _liczy(WYBOR_PRZEJSCIE, dane, NA_31_12_2026)
    assert {klucz: wynik.kwota(klucz).wartosc for klucz in oczekiwane} == oczekiwane


def test_przejscie_008_skladniki_bez_przeksztalcenia() -> None:
    dane = _przejscie(ZERA, skladniki=(_skladnik("100000", "60000"),))
    with pytest.raises(Odmowa) as blad:
        _liczy(WYBOR_PRZEJSCIE, dane, NA_31_12_2026)
    assert blad.value.kod == "cit.estonski_skladniki_bez_przeksztalcenia"
    assert blad.value.pole == "skladniki"


def _zaplata(
    lata: int,
    ostatni: date | None,
    przeksztalcenie: Przeksztalcenie = Przeksztalcenie.BRAK,
    *,
    w_czesciach: bool = False,
    pierwszy_rok_do: date = date(2027, 12, 31),
) -> DaneZaplatyPrzejscia:
    return DaneZaplatyPrzejscia(
        pierwszy_rok_od=date(2027, 1, 1),
        pierwszy_rok_do=pierwszy_rok_do,
        lata_ryczaltu=lata,
        ostatni_rok_do=ostatni,
        przeksztalcenie=przeksztalcenie,
        w_czesciach=w_czesciach,
    )


def test_zaplata_001_trzy_lata_termin_koniec_stycznia() -> None:
    wynik = _liczy(WYBOR_ZAPLATA_PRZEJSCIA, _zaplata(3, date(2029, 12, 31)), NA_31_12_2026)
    assert wynik.ustalenie("wygasa").wartosc is False
    assert wynik.ustalenie("termin").wartosc == date(2030, 1, 31)


def test_zaplata_002_cztery_lata_wygasa_bez_terminu() -> None:
    wynik = _liczy(WYBOR_ZAPLATA_PRZEJSCIA, _zaplata(4, date(2030, 12, 31)), NA_31_12_2026)
    assert wynik.ustalenie("wygasa").wartosc is True
    assert wynik.termin("termin") is None


def test_zaplata_003_piec_lat_trwa_wygasa() -> None:
    wynik = _liczy(WYBOR_ZAPLATA_PRZEJSCIA, _zaplata(5, None), NA_31_12_2026)
    assert wynik.ustalenie("wygasa").wartosc is True


def test_zaplata_004_spolka_w_calosci_koniec_trzeciego_miesiaca() -> None:
    wynik = _liczy(WYBOR_ZAPLATA_PRZEJSCIA, _zaplata(1, None, Przeksztalcenie.SPOLKI), NA_31_12_2026)
    assert wynik.ustalenie("wygasa").wartosc is False
    assert wynik.ustalenie("termin_calosci").wartosc == date(2027, 3, 31)
    assert wynik.termin("termin") is None


def test_zaplata_005_jdg_w_czesciach_dwa_lata_od_konca_pierwszego_roku() -> None:
    dane = _zaplata(
        1,
        None,
        Przeksztalcenie.JDG_LUB_SPOLKI_OSOBOWEJ,
        w_czesciach=True,
        pierwszy_rok_do=date(2027, 12, 31),
    )
    wynik = _liczy(WYBOR_ZAPLATA_PRZEJSCIA, dane, NA_31_12_2026)
    assert wynik.ustalenie("termin_calosci").wartosc == date(2027, 3, 31)
    assert wynik.ustalenie("ostatni_dzien_czesci").wartosc == date(2029, 12, 31)


def _strata(
    rok_od: date,
    *,
    rok_straty_od: date = date(2025, 1, 1),
    pierwszy: date | None = date(2027, 1, 1),
    numer: int | None = None,
    lata: int | None = None,
) -> DaneStratyPrzedRyczaltem:
    return DaneStratyPrzedRyczaltem(
        rok_od=rok_od,
        rok_straty_od=rok_straty_od,
        pierwszy_rok_ryczaltu_od=pierwszy,
        numer_przed_ryczaltem=numer,
        lata_ryczaltu_po_zakonczeniu=lata,
    )


# Wynik w kolejności: strata bez połowy, strata wygasła, prawo utracone.
STRATA_PRZYKLADY = [
    pytest.param(_strata(date(2026, 1, 1), numer=1), (True, False, False), id="001"),
    pytest.param(_strata(date(2026, 3, 19), numer=2), (True, False, False), id="002"),
    pytest.param(_strata(date(2026, 3, 19), numer=3), (False, False, False), id="003"),
    pytest.param(_strata(date(2026, 12, 31), numer=1), (True, False, False), id="004"),
    pytest.param(_strata(date(2027, 1, 1)), (False, True, False), id="005"),
    pytest.param(_strata(date(2027, 1, 2)), (False, True, False), id="006"),
    pytest.param(_strata(date(2026, 1, 1), numer=1, lata=3), (False, False, True), id="007"),
    pytest.param(_strata(date(2026, 1, 1), numer=1, lata=4), (True, False, False), id="008"),
    pytest.param(_strata(date(2026, 1, 1), numer=1, lata=5), (True, False, False), id="009"),
    pytest.param(_strata(date(2026, 1, 1), numer=1, pierwszy=None), (False, False, False), id="010"),
    pytest.param(
        _strata(date(2032, 1, 1), rok_straty_od=date(2031, 1, 1)), (False, False, False), id="011"
    ),
    pytest.param(_strata(date(2032, 1, 1)), (False, True, False), id="012"),
    pytest.param(
        _strata(date(2031, 1, 1), rok_straty_od=date(2026, 12, 31)), (False, True, False), id="013"
    ),
    pytest.param(
        _strata(date(2031, 1, 1), rok_straty_od=date(2027, 1, 1)), (False, False, False), id="014"
    ),
]


@pytest.mark.parametrize(("dane", "oczekiwane"), STRATA_PRZYKLADY)
def test_strata_przed_ryczaltem_z_przykladow(
    dane: DaneStratyPrzedRyczaltem, oczekiwane: tuple[bool, bool, bool]
) -> None:
    wynik = _liczy(WYBOR_STRATA_PRZED_RYCZALTEM, dane, NA_31_12_2026)
    bez_polowy, wygasla, utracone = oczekiwane
    assert wynik.ustalenie("strata_bez_polowy").wartosc is bez_polowy
    assert wynik.ustalenie("strata_wygasla").wartosc is wygasla
    assert wynik.ustalenie("prawo_utracone").wartosc is utracone


def _po_wyjsciu(przychody: str, koszty: str, fundusz: str, warunki: bool) -> DanePoWyjsciu:
    return DanePoWyjsciu(
        przychody_z_ryczaltu_poza_wynikiem=Decimal(przychody),
        koszty_z_ryczaltu_w_wyniku=Decimal(koszty),
        fundusz_inwestycyjny_w_kosztach=Decimal(fundusz),
        warunki_28j_2_do_6_spelnione=warunki,
    )


PO_WYJSCIU_PRZYKLADY = [
    pytest.param(
        _po_wyjsciu("7000", "2500", "0", True),
        _liczby(fundusz_do_przychodu="0", przychod_doliczany="7000", koszt_wylaczony="2500"),
        id="001",
    ),
    pytest.param(
        _po_wyjsciu("0", "0", "30000", False),
        _liczby(fundusz_do_przychodu="30000", przychod_doliczany="30000", koszt_wylaczony="0"),
        id="002",
    ),
    pytest.param(
        _po_wyjsciu("0", "0", "30000", True),
        _liczby(fundusz_do_przychodu="0", przychod_doliczany="0", koszt_wylaczony="0"),
        id="003",
    ),
]


@pytest.mark.parametrize(("dane", "oczekiwane"), PO_WYJSCIU_PRZYKLADY)
def test_po_wyjsciu_z_przykladow(dane: DanePoWyjsciu, oczekiwane: dict[str, Decimal]) -> None:
    wynik = _liczy(WYBOR_PO_WYJSCIU, dane, NA_31_12_2030)
    assert {klucz: wynik.kwota(klucz).wartosc for klucz in oczekiwane} == oczekiwane
