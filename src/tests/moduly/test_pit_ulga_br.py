"""Ulga B+R: odliczenie z resztami, zwrot i oddanie zwrotu. Oczekiwane wartości są z przykładów kroku N02-3-4."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_br import OddanieZwrotu, ResztaRoku, UlgaBr, ZwrotBr
from eliczydlo.moduly.pit.reguly_br import ULGA_BR, ZWROT_BR, ZWROT_ODDANIE
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

DZIEN = date(2026, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
# Wspólnik spółki cywilnej na podatku liniowym, według udziału z dnia kosztu.
WSPOLNIK_LINIOWY = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)

_OD_2022 = Okno(date(2022, 1, 1), None)
_PODSTAWA_SKALA = (Podstawa("DU/1991/350", "art. 27 ust. 1"),)

# Wiersz 1 skali: najniższa stawka, którą bierze zwrot ulgi B+R przy skali.
_SKALA = Tabela(
    klucz="pit.skala",
    nazwa="Skala podatkowa",
    jednostka_progu=Jednostka.ZL,
    wiersze=(
        WierszTabeli(
            kod="1",
            nazwa="do 120 000 zł",
            ponad=None,
            do=Decimal("120000"),
            do_wlacznie=True,
            wartosci=(
                Wartosc("pit.skala/1/stawka", "Stawka", Decimal("0.12"), Jednostka.ULAMEK, _OD_2022, _PODSTAWA_SKALA),
            ),
        ),
        WierszTabeli(
            kod="2",
            nazwa="ponad 120 000 zł",
            ponad=Decimal("120000"),
            do=None,
            do_wlacznie=False,
            wartosci=(
                Wartosc("pit.skala/2/stawka", "Stawka", Decimal("0.32"), Jednostka.ULAMEK, _OD_2022, _PODSTAWA_SKALA),
            ),
        ),
    ),
    okno=_OD_2022,
    podstawy=_PODSTAWA_SKALA,
)

_WARTOSCI: dict[str, Wartosc] = {
    "pit.br_lata_odliczenia": Wartosc(
        "pit.br_lata_odliczenia",
        "Liczba lat, w których można odliczyć resztę ulgi B+R",
        Decimal("6"),
        Jednostka.LATA,
        Okno(date(2017, 1, 1), None),
        (Podstawa("DU/1991/350", "art. 26e ust. 8"),),
    ),
    "pit.br_zwrot_stawka_liniowy": Wartosc(
        "pit.br_zwrot_stawka_liniowy",
        "Stawka zwrotu ulgi B+R na podatku liniowym",
        Decimal("0.19"),
        Jednostka.ULAMEK,
        Okno(date(2017, 1, 1), None),
        (Podstawa("DU/1991/350", "art. 26ea ust. 1 pkt 2"),),
    ),
    "pit.br_zwrot_lata": Wartosc(
        "pit.br_zwrot_lata",
        "Liczba lat, w których zwrot ulgi B+R podlega oddaniu",
        Decimal("3"),
        Jednostka.LATA,
        Okno(date(2018, 1, 1), None),
        (Podstawa("DU/1991/350", "art. 26ea ust. 5"),),
    ),
}


class PrzepisyUlgi:
    """Przepisy do testów ulgi B+R: wartości przepisane z opisu kroku i skala z wierszem 1 od 2022 r.

    Zbiór z `przepisy/dane` nie jest tu czytany, żeby wartości oczekiwane nie zależały od stanu danych.
    """

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = _WARTOSCI[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")
        return wartosc

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez regułę ulgi B+R w tym teście.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez regułę ulgi B+R w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz != "pit.skala":
            raise KeyError(klucz)
        return _SKALA

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez regułę ulgi B+R w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez regułę ulgi B+R w tym teście.")


def _licz[D](wybor: Wybor[D], dane: D, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN) -> Obliczenie:
    return policz(wybor, dane, cechy=cechy, na_dzien=dzien, przepisy=PrzepisyUlgi())


def _ulga(dochod: str, dostepny: str, przyslugujace: str, reszty: tuple[ResztaRoku, ...] = ()) -> UlgaBr:
    return UlgaBr(Decimal(dochod), Decimal(dostepny), Decimal(przyslugujace), reszty)


def _zwrot(nieodliczone: str, rok: int, msp: bool | None = None, wczesniejsza: bool = False) -> ZwrotBr:
    return ZwrotBr(Decimal(nieodliczone), rok, msp, wczesniejsza)


# Odliczenie od podstawy.


def test_u1_limit_z_dochodu_dostepnego_przepuszcza_13000_bez_reszty() -> None:
    ob = _licz(ULGA_BR, _ulga("100000", "80000", "13000"))
    assert ob.kwota("odliczenie").wartosc == Decimal("13000")
    assert ob.kwota("nieodliczone").wartosc == Decimal("0")


def test_u2_dochod_dostepny_9999_ogranicza_odliczenie_do_9999() -> None:
    ob = _licz(ULGA_BR, _ulga("10000", "9999", "13000"))
    assert ob.kwota("odliczenie").wartosc == Decimal("9999")
    assert ob.kwota("nieodliczone").wartosc == Decimal("3001")


def test_u2a_dochod_ze_zrodla_9999_ogranicza_odliczenie_do_9999() -> None:
    ob = _licz(ULGA_BR, _ulga("9999", "10000", "13000"))
    assert ob.kwota("odliczenie").wartosc == Decimal("9999")
    assert ob.kwota("nieodliczone").wartosc == Decimal("3001")


def test_u3_strata_daje_limit_zero_i_caly_zwrot_do_nieodliczonej() -> None:
    ob = _licz(ULGA_BR, _ulga("-5000", "0", "13000"))
    assert ob.kwota("odliczenie").wartosc == Decimal("0")
    assert ob.kwota("nieodliczone").wartosc == Decimal("13000")


def test_u4_reszta_2019_wygasa_a_reszta_2020_wchodzi_przed_biezacym() -> None:
    reszty = (ResztaRoku(1, 2019, Decimal("1000")), ResztaRoku(2, 2020, Decimal("2000")))
    ob = _licz(ULGA_BR, _ulga("3000", "3000", "5000", reszty))
    assert ob.kwota("odliczenie").wartosc == Decimal("3000")
    assert ob.kwota("nieodliczone").wartosc == Decimal("4000")
    assert ob.ustalenie("koniec.1").wartosc == date(2025, 12, 31)
    assert ob.ustalenie("wazna.1").wartosc is False
    assert ob.ustalenie("wazna.2").wartosc is True


def test_u5_jedna_reszta_2021_wazna_do_2027_daje_3000_i_3000() -> None:
    reszty = (ResztaRoku(3, 2021, Decimal("1000")),)
    ob = _licz(ULGA_BR, _ulga("3000", "3000", "5000", reszty))
    assert ob.kwota("odliczenie").wartosc == Decimal("3000")
    assert ob.kwota("nieodliczone").wartosc == Decimal("3000")
    assert ob.ustalenie("koniec.3").wartosc == date(2027, 12, 31)


def test_u6_rok_2025_liczy_skala_z_danymi_u2() -> None:
    ob = _licz(ULGA_BR, _ulga("10000", "9999", "13000"), dzien=date(2025, 12, 31))
    assert ob.kwota("odliczenie").wartosc == Decimal("9999")
    assert ob.kwota("nieodliczone").wartosc == Decimal("3001")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_br_ryczalt", id="U7-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_br_u_wspolnika", id="U7-spolka-cywilna"),
        pytest.param(SPOLKA_ZOO, "pit.ulga_br_spolka", id="U7-spolka-zoo"),
    ],
)
def test_u7_formy_bez_ulgi_dostaja_odmowe_z_kodem(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(ULGA_BR, _ulga("10000", "9999", "13000"), cechy=cechy)
    assert blad.value.kod == kod


def test_u8_wspolnik_zaokragla_limit_do_grosza_333_33() -> None:
    # Dochód i dostępny po 1 000 / 3, przysługuje 1 000: limit 333,33, nieodliczone 666,67.
    udzial = Decimal(1000) / Decimal(3)
    ob = _licz(ULGA_BR, UlgaBr(udzial, udzial, Decimal("1000"), ()), cechy=WSPOLNIK_LINIOWY)
    assert ob.kwota("limit").wartosc == Decimal("333.33")
    assert ob.kwota("odliczenie").wartosc == Decimal("333.33")
    assert ob.kwota("nieodliczone").wartosc == Decimal("666.67")


def test_u8a_wspolnik_zaokragla_limit_w_dol_do_grosza_666_66() -> None:
    # Dochód i dostępny po 2 000 / 3, przysługuje 1 000: limit 666,66 (w dół, bo nie może
    # przekroczyć dochodu), nieodliczone 333,34.
    udzial = Decimal(2000) / Decimal(3)
    ob = _licz(ULGA_BR, UlgaBr(udzial, udzial, Decimal("1000"), ()), cechy=WSPOLNIK_LINIOWY)
    assert ob.kwota("limit").wartosc == Decimal("666.66")
    assert ob.kwota("odliczenie").wartosc == Decimal("666.66")
    assert ob.kwota("nieodliczone").wartosc == Decimal("333.34")


# Zwrot ulgi przy rozpoczęciu działalności.


def test_z1_skala_rozpoczeta_2026_daje_zwrot_360_12() -> None:
    ob = _licz(ZWROT_BR, _zwrot("3001", 2026), cechy=JDG_SKALA)
    assert ob.kwota("zwrot").wartosc == Decimal("360.12")
    assert ob.ustalenie("przysluguje").wartosc is True


def test_z2_liniowy_rozpoczety_2026_daje_zwrot_570_19() -> None:
    ob = _licz(ZWROT_BR, _zwrot("3001", 2026), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("570.19")


def test_z3_rok_nastepny_dla_msp_daje_zwrot_190_00() -> None:
    ob = _licz(ZWROT_BR, _zwrot("1000", 2025, msp=True), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("190.00")
    assert ob.ustalenie("przysluguje").wartosc is True


def test_z4_rok_nastepny_dla_nie_msp_nie_daje_zwrotu() -> None:
    ob = _licz(ZWROT_BR, _zwrot("1000", 2025, msp=False), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0")
    assert ob.ustalenie("przysluguje").wartosc is False


def test_z5_rok_nastepny_bez_odpowiedzi_o_msp_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(ZWROT_BR, _zwrot("1000", 2025, msp=None), cechy=JDG_LINIOWY)
    assert blad.value.kod == "pit.br_brak_msp"
    assert blad.value.pole == "msp"


def test_z6_trzeci_rok_po_rozpoczeciu_nie_daje_zwrotu() -> None:
    ob = _licz(ZWROT_BR, _zwrot("1000", 2024, msp=True), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0")
    assert ob.ustalenie("przysluguje").wartosc is False


def test_z7_wczesniejsza_dzialalnosc_nie_daje_zwrotu() -> None:
    ob = _licz(ZWROT_BR, _zwrot("1000", 2026, wczesniejsza=True), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0")
    assert ob.ustalenie("przysluguje").wartosc is False


def test_z8_skala_rok_2025_daje_zwrot_120_00() -> None:
    ob = _licz(ZWROT_BR, _zwrot("1000", 2025), cechy=JDG_SKALA, dzien=date(2025, 12, 31))
    assert ob.kwota("zwrot").wartosc == Decimal("120.00")


# Art. 26ea ust. 1 pkt 2 nie każe zaokrąglać zwrotu, więc 0,50 zł po 19 % daje 0,095 zł, a nie 0,10 zł.
def test_z10_liniowy_nie_zaokragla_zwrotu_do_grosza() -> None:
    ob = _licz(ZWROT_BR, _zwrot("0.50", 2026), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0.095")


# 0,49 zł po 19 % daje 0,0931 zł, a po zaokrągleniu byłoby 0,09 zł.
def test_z11_liniowy_zwrot_ponizej_grosza_zostaje_bez_zaokraglenia() -> None:
    ob = _licz(ZWROT_BR, _zwrot("0.49", 2026), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0.0931")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.br_zwrot_ryczalt", id="Z9-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.br_zwrot_u_wspolnika", id="Z9-spolka-cywilna"),
        pytest.param(SPOLKA_ZOO, "pit.br_zwrot_spolka", id="Z9-spolka-zoo"),
    ],
)
def test_z9_formy_bez_zwrotu_dostaja_odmowe_z_kodem(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(ZWROT_BR, _zwrot("1000", 2026), cechy=cechy)
    assert blad.value.kod == kod


def test_z10b_polowa_grosza_nie_zaokragla_zwrotu_do_0_10() -> None:
    # Art. 26ea ust. 1 pkt 2: 19 % nieodliczonego odliczenia, czyli 0,50 × 19 % = 0,0950 zł. Przepis nie każe zaokrąglać.
    ob = _licz(ZWROT_BR, _zwrot("0.50", 2026), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0.0950")


def test_z10c_ponizej_polowy_grosza_nie_zaokragla_zwrotu_do_0_09() -> None:
    # Art. 26ea ust. 1 pkt 2: 0,49 × 19 % = 0,0931 zł. Przepis nie każe zaokrąglać w dół.
    ob = _licz(ZWROT_BR, _zwrot("0.49", 2026), cechy=JDG_LINIOWY)
    assert ob.kwota("zwrot").wartosc == Decimal("0.0931")


# Oddanie zwrotu przy likwidacji albo upadłości.


def test_o1_zdarzenie_30_12_2029_przed_granica_daje_570_19() -> None:
    ob = _licz(ZWROT_ODDANIE, OddanieZwrotu(Decimal("570.19"), 2026, date(2029, 12, 30)))
    assert ob.kwota("do_oddania").wartosc == Decimal("570.19")
    assert ob.ustalenie("granica").wartosc == date(2029, 12, 31)


def test_o2_zdarzenie_31_12_2029_w_dniu_granicy_nadal_daje_570_19() -> None:
    ob = _licz(ZWROT_ODDANIE, OddanieZwrotu(Decimal("570.19"), 2026, date(2029, 12, 31)))
    assert ob.kwota("do_oddania").wartosc == Decimal("570.19")


def test_o3_zdarzenie_1_01_2030_po_uplywie_daje_zero() -> None:
    ob = _licz(ZWROT_ODDANIE, OddanieZwrotu(Decimal("570.19"), 2026, date(2030, 1, 1)))
    assert ob.kwota("do_oddania").wartosc == Decimal("0")


def test_o4_ryczalt_oddaje_zwrot_z_wczesniejszego_zeznania() -> None:
    ob = _licz(ZWROT_ODDANIE, OddanieZwrotu(Decimal("570.19"), 2026, date(2028, 6, 30)), cechy=JDG_RYCZALT)
    assert ob.kwota("do_oddania").wartosc == Decimal("570.19")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_CYWILNA, "pit.br_zwrot_oddanie_u_wspolnika", id="O5-spolka-cywilna"),
        pytest.param(SPOLKA_ZOO, "pit.br_zwrot_oddanie_spolka", id="O5-spolka-zoo"),
    ],
)
def test_o5_formy_bez_oddania_dostaja_odmowe_z_kodem(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(ZWROT_ODDANIE, OddanieZwrotu(Decimal("570.19"), 2026, date(2028, 6, 30)), cechy=cechy)
    assert blad.value.kod == kod


def test_o6_zwrot_za_2024_zdarzenie_2025_granica_2027() -> None:
    ob = _licz(
        ZWROT_ODDANIE,
        OddanieZwrotu(Decimal("120"), 2024, date(2025, 6, 30)),
        dzien=date(2025, 12, 31),
    )
    assert ob.kwota("do_oddania").wartosc == Decimal("120.00")
    assert ob.ustalenie("granica").wartosc == date(2027, 12, 31)
