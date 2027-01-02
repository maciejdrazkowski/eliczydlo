"""Składka zdrowotna ryczałtu właściciela za miesiąc (art. 81 ust. 2e do 2h).

Wiersze R są przepisane z przykładów, a oczekiwane wyniki nie są liczone kodem, który testujemy.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.zus.dane_zdrowotna import DaneSkladkiRyczaltowej, PrzychodyRyczaltu
from eliczydlo.moduly.zus.podstawy_zdrowotna import ROZP_5_2
from eliczydlo.moduly.zus.reguly_zdrowotna import ZDROWOTNA_MIESIAC_RYCZALT
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.CZYNNY,
)
JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

UST_9B = "art. 82 ust. 9b"


def _miesiac(rok: int, miesiac: int) -> Okres:
    return Okres(date(rok, miesiac, 1), date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]))


def _przychody(
    przychody: str = "0",
    zbycie: str = "0",
    zawieszenie: str = "0",
    miesiace_zwolnione: str = "0",
    bez_podatku: str = "0",
    skladki: str = "0",
) -> PrzychodyRyczaltu:
    return PrzychodyRyczaltu(
        Decimal(przychody),
        Decimal(zbycie),
        Decimal(zawieszenie),
        Decimal(miesiace_zwolnione),
        Decimal(bez_podatku),
        Decimal(skladki),
    )


@dataclass(frozen=True)
class Wejscie:
    nr: str
    cechy: Cechy
    miesiac: Okres
    biezace: PrzychodyRyczaltu
    poprzedni_rok: PrzychodyRyczaltu | None = None

    def dane(self) -> DaneSkladkiRyczaltowej:
        return DaneSkladkiRyczaltowej(self.miesiac, self.biezace, self.poprzedni_rok, False, "")


def _policz(dane: DaneSkladkiRyczaltowej, cechy: Cechy, miesiac: Okres) -> Obliczenie:
    return policz(ZDROWOTNA_MIESIAC_RYCZALT, dane, cechy=cechy, na_dzien=miesiac.do, przepisy=PRZEPISY)


# Wiersze R: wejście, podstawa i składka w zł. Podstawa to przeciętne wynagrodzenie razy udział z progu.
PRZYKLADY_R: tuple[tuple[Wejscie, str, str], ...] = (
    (Wejscie("R01", JDG_RYCZALT, _miesiac(2026, 5), _przychody("60000")), "5537.18", "498.35"),
    (Wejscie("R02", JDG_RYCZALT, _miesiac(2026, 5), _przychody("60001")), "9228.64", "830.58"),
    (Wejscie("R03", JDG_RYCZALT, _miesiac(2026, 5), _przychody("59999")), "5537.18", "498.35"),
    (Wejscie("R04", JDG_RYCZALT, _miesiac(2026, 5), _przychody("300000")), "9228.64", "830.58"),
    (
        Wejscie("R05", JDG_RYCZALT, _miesiac(2026, 5), _przychody("61500", skladki="1600")),
        "5537.18",
        "498.35",
    ),
    (Wejscie("R06", JDG_RYCZALT, _miesiac(2026, 5), _przychody("300001")), "16611.55", "1495.04"),
    (
        Wejscie(
            "R07",
            JDG_RYCZALT,
            _miesiac(2026, 5),
            _przychody("90000"),
            poprzedni_rok=_przychody("45000"),
        ),
        "5537.18",
        "498.35",
    ),
    (
        Wejscie("R08", JDG_RYCZALT, _miesiac(2026, 5), _przychody("320000", zbycie="30000")),
        "9228.64",
        "830.58",
    ),
    (
        Wejscie(
            "R09",
            JDG_RYCZALT,
            _miesiac(2026, 5),
            _przychody("70000", zawieszenie="6000", miesiace_zwolnione="5000", bez_podatku="1000"),
        ),
        "5537.18",
        "498.35",
    ),
    (
        Wejscie("R10", JDG_RYCZALT, _miesiac(2026, 5), _przychody("1000", skladki="1600")),
        "5537.18",
        "498.35",
    ),
    (Wejscie("R11", JDG_RYCZALT, _miesiac(2025, 12), _przychody("40000")), "5129.51", "461.66"),
    (Wejscie("R12", JDG_RYCZALT, _miesiac(2026, 1), _przychody("40000")), "5537.18", "498.35"),
    (Wejscie("R13", JDG_RYCZALT, _miesiac(2025, 1), _przychody("40000")), "5129.51", "461.66"),
    (Wejscie("R18", JDG_RYCZALT, _miesiac(2026, 5), _przychody("299999")), "9228.64", "830.58"),
)


@pytest.mark.parametrize(("wejscie", "podstawa", "skladka"), PRZYKLADY_R, ids=[w.nr for w, _, _ in PRZYKLADY_R])
def test_przyklad_r_podstawa_i_skladka_ryczaltu(wejscie: Wejscie, podstawa: str, skladka: str) -> None:
    ob = _policz(wejscie.dane(), wejscie.cechy, wejscie.miesiac)
    assert ob.kwota("podstawa_zdrowotna").wartosc == Decimal(podstawa)
    assert ob.kwota("skladka_zdrowotna").wartosc == Decimal(skladka)


def test_przyklad_r07_poprzedni_rok_przy_oswiadczeniu_z_ust_2h() -> None:
    wejscie = PRZYKLADY_R[6][0]
    ob = _policz(wejscie.dane(), wejscie.cechy, wejscie.miesiac)
    assert ob.ustalenie("rok_przychodu").wartosc == "poprzedni"


def test_przyklad_r01_bez_oswiadczenia_liczy_sie_biezacy_rok() -> None:
    wejscie = PRZYKLADY_R[0][0]
    ob = _policz(wejscie.dane(), wejscie.cechy, wejscie.miesiac)
    assert ob.ustalenie("rok_przychodu").wartosc == "biezacy"


def test_slad_skladka_zaokraglona_cytuje_rozporzadzenie_o_skladkach() -> None:
    wejscie = PRZYKLADY_R[0][0]
    ob = _policz(wejscie.dane(), wejscie.cechy, wejscie.miesiac)
    assert ROZP_5_2 in ob.kwota("skladka_zdrowotna").przepisy


def test_przyklad_r14_brak_przecietnego_na_2027_to_odmowa() -> None:
    wejscie = Wejscie("R14", JDG_RYCZALT, _miesiac(2027, 1), _przychody("40000"))
    with pytest.raises(Odmowa) as blad:
        _policz(wejscie.dane(), wejscie.cechy, wejscie.miesiac)
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_przyklad_r15_zwolniony_zerowa_skladke_z_powodem() -> None:
    miesiac = _miesiac(2026, 5)
    dane = DaneSkladkiRyczaltowej(miesiac, _przychody("40000"), None, True, UST_9B)
    ob = _policz(dane, JDG_RYCZALT, miesiac)
    assert ob.kwota("podstawa_zdrowotna").wartosc == Decimal(0)
    assert ob.kwota("skladka_zdrowotna").wartosc == Decimal(0)
    assert ob.kwota("skladka_zdrowotna").wzor == UST_9B


def test_przyklad_r16_skala_nie_liczy_od_przychodu() -> None:
    miesiac = _miesiac(2026, 5)
    dane = DaneSkladkiRyczaltowej(miesiac, _przychody("40000"), None, False, "")
    with pytest.raises(Odmowa) as blad:
        _policz(dane, JDG_SKALA, miesiac)
    assert blad.value.kod == "zus.zdrowotna_od_dochodu"


def test_przyklad_r17_spolka_zoo_nie_placi_skladki_zdrowotnej() -> None:
    miesiac = _miesiac(2026, 5)
    dane = DaneSkladkiRyczaltowej(miesiac, _przychody("40000"), None, False, "")
    with pytest.raises(Odmowa) as blad:
        _policz(dane, SPOLKA_ZOO, miesiac)
    assert blad.value.kod == "zus.zdrowotna_nie_firma"
