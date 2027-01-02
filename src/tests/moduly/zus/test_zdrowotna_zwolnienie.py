"""Zwolnienia ze składki zdrowotnej właściciela (art. 82 ust. 8 do 9b) i składka kwotowa (art. 81 ust. 2ya i 2za).

Przykłady Z, ZK i K są przepisane z opisu kroku N07-3-2. Oczekiwane wyniki nie są liczone kodem, który testujemy.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.zus.dane_zdrowotna import DaneKwotowe, DaneZwolnienia, StopienNiepelnosprawnosci
from eliczydlo.moduly.zus.reguly_zdrowotna import (
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)

TAK = "tak"
NIE = "nie"
BRAK_PRZEPISU = "nie dotyczy"
UST_8_PKT_1 = "art. 82 ust. 8 pkt 1"
UST_9_PKT_1 = "art. 82 ust. 9 pkt 1"
UST_9A = "art. 82 ust. 9a"
UST_9B = "art. 82 ust. 9b"


def _miesiac(rok: int, miesiac: int) -> Okres:
    return Okres(date(rok, miesiac, 1), date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]))


@dataclass(frozen=True)
class Wejscie:
    nr: str
    cechy: Cechy
    miesiac: Okres
    swiadczenie: Decimal | None = None
    stopien: StopienNiepelnosprawnosci = StopienNiepelnosprawnosci.BRAK
    zasilek: Decimal | None = None
    etat: Decimal | None = None
    przychod: Decimal | None = None

    def dane(self) -> DaneZwolnienia:
        return DaneZwolnienia(
            self.miesiac, self.swiadczenie, self.stopien, self.zasilek, self.etat, self.przychod
        )


def _zwolnienie(wejscie: Wejscie) -> Obliczenie:
    return policz(
        ZDROWOTNA_ZWOLNIENIE,
        wejscie.dane(),
        cechy=wejscie.cechy,
        na_dzien=wejscie.miesiac.do,
        przepisy=PRZEPISY,
    )


# Wiersze Z z opisu: wejście, wynik tak/nie i przepis z tekstu wyniku.
PRZYKLADY_Z: tuple[tuple[Wejscie, str, str], ...] = (
    (Wejscie("Z01", JDG_SKALA, _miesiac(2025, 2), Decimal("2500"), przychod=Decimal("890.48")), TAK, UST_8_PKT_1),
    (Wejscie("Z02", JDG_SKALA, _miesiac(2025, 2), Decimal("2500"), przychod=Decimal("890.49")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z03", JDG_SKALA, _miesiac(2025, 2), Decimal("2500"), przychod=Decimal("890.47")), TAK, UST_8_PKT_1),
    (Wejscie("Z04", JDG_LINIOWY, _miesiac(2026, 5), Decimal("4806"), przychod=Decimal("500")), TAK, UST_8_PKT_1),
    (Wejscie("Z05", JDG_LINIOWY, _miesiac(2026, 5), Decimal("4806.01"), przychod=Decimal("500")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z06", JDG_LINIOWY, _miesiac(2026, 5), Decimal("4805.99"), przychod=Decimal("500")), TAK, UST_8_PKT_1),
    (Wejscie("Z07", JDG_SKALA, _miesiac(2026, 2), Decimal("2500"), przychod=Decimal("960")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z08", JDG_SKALA, _miesiac(2026, 3), Decimal("2500"), przychod=Decimal("960")), TAK, UST_8_PKT_1),
    (Wejscie("Z09", JDG_SKALA, _miesiac(2026, 12), Decimal("4900"), przychod=Decimal("500")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z10", JDG_SKALA, _miesiac(2027, 1), Decimal("4900"), przychod=Decimal("500")), TAK, UST_8_PKT_1),
    (
        Wejscie("Z11", JDG_SKALA, _miesiac(2025, 2), stopien=StopienNiepelnosprawnosci.UMIARKOWANY, przychod=Decimal("890.48")),
        TAK,
        UST_9_PKT_1,
    ),
    (
        Wejscie("Z12", JDG_SKALA, _miesiac(2025, 2), stopien=StopienNiepelnosprawnosci.ZNACZNY, przychod=Decimal("890.49")),
        NIE,
        BRAK_PRZEPISU,
    ),
    (
        Wejscie("Z13", JDG_SKALA, _miesiac(2025, 2), stopien=StopienNiepelnosprawnosci.UMIARKOWANY, przychod=Decimal("890.47")),
        TAK,
        UST_9_PKT_1,
    ),
    (
        Wejscie("Z14", JDG_SKALA, _miesiac(2026, 5), stopien=StopienNiepelnosprawnosci.LEKKI, przychod=Decimal("100")),
        NIE,
        BRAK_PRZEPISU,
    ),
    (Wejscie("Z15", JDG_LINIOWY, _miesiac(2026, 5), zasilek=Decimal("1000.00")), TAK, UST_9A),
    (Wejscie("Z16", JDG_LINIOWY, _miesiac(2026, 5), zasilek=Decimal("1000.01")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z17", JDG_LINIOWY, _miesiac(2026, 5), zasilek=Decimal("999.99")), TAK, UST_9A),
    (Wejscie("Z18", JDG_RYCZALT, _miesiac(2026, 5), etat=Decimal("4806"), przychod=Decimal("2403")), TAK, UST_9B),
    (Wejscie("Z19", JDG_RYCZALT, _miesiac(2026, 5), etat=Decimal("4806"), przychod=Decimal("2403.01")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z20", JDG_RYCZALT, _miesiac(2026, 5), etat=Decimal("4805.99"), przychod=Decimal("2402.99")), TAK, UST_9B),
    (Wejscie("Z21", JDG_RYCZALT, _miesiac(2026, 5), etat=Decimal("4806.01"), przychod=Decimal("100")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z22", JDG_SKALA, _miesiac(2026, 5), etat=Decimal("4806"), przychod=Decimal("100")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z23", JDG_RYCZALT, _miesiac(2026, 12), etat=Decimal("4806"), przychod=Decimal("2450")), NIE, BRAK_PRZEPISU),
    (Wejscie("Z24", JDG_RYCZALT, _miesiac(2027, 1), etat=Decimal("4806"), przychod=Decimal("2450")), TAK, UST_9B),
)


@pytest.mark.parametrize(("wejscie", "wynik", "przepis"), PRZYKLADY_Z, ids=[w.nr for w, _, _ in PRZYKLADY_Z])
def test_przyklad_z_zwolnienie_z_skladki(wejscie: Wejscie, wynik: str, przepis: str) -> None:
    ob = _zwolnienie(wejscie)
    assert ob.ustalenie("zwolnienie").wartosc == (wynik == TAK)
    assert ob.ustalenie("zwolnienie_przepis").wartosc == przepis


def test_przyklad_z25_przychod_nieznany_to_odmowa_z_polem() -> None:
    wejscie = Wejscie("Z25", JDG_SKALA, _miesiac(2026, 5), swiadczenie=Decimal("2500"))
    with pytest.raises(Odmowa) as blad:
        _zwolnienie(wejscie)
    assert blad.value.kod == "zus.zdrowotna_przychod_nieznany"
    assert blad.value.pole == "przychod"


def test_przyklad_z26_spolka_zoo_nie_placi_skladki_zdrowotnej() -> None:
    wejscie = Wejscie("Z26", SPOLKA_ZOO, _miesiac(2026, 5), zasilek=Decimal("900"))
    with pytest.raises(Odmowa) as blad:
        _zwolnienie(wejscie)
    assert blad.value.kod == "zus.zdrowotna_nie_firma"


def test_przyklad_z27_brak_minimalnej_emerytury_od_1_03_2027() -> None:
    wejscie = Wejscie("Z27", JDG_SKALA, _miesiac(2027, 3), swiadczenie=Decimal("2500"), przychod=Decimal("500"))
    with pytest.raises(Odmowa) as blad:
        _zwolnienie(wejscie)
    assert blad.value.kod == "przepisy.brak_wartosci"


# Wiersze ZK z opisu: zwolnienie kwotowe ocenia tylko zasiłek, a ZK04 pokazuje, że świadczenie i przychód nie mają znaczenia.
PRZYKLADY_ZK: tuple[tuple[str, Cechy, Okres, Decimal | None, str, str], ...] = (
    ("ZK01", SPOLKA_ZOO, _miesiac(2026, 5), Decimal("999.99"), TAK, UST_9A),
    ("ZK02", JDG_SKALA, _miesiac(2026, 5), Decimal("1000.00"), TAK, UST_9A),
    ("ZK03", SPOLKA_CYWILNA, _miesiac(2026, 5), Decimal("1000.01"), NIE, BRAK_PRZEPISU),
    ("ZK05", JDG_RYCZALT, _miesiac(2025, 1), Decimal("900"), TAK, UST_9A),
)


@pytest.mark.parametrize(
    ("nr", "cechy", "miesiac", "zasilek", "wynik", "przepis"),
    PRZYKLADY_ZK,
    ids=[zk[0] for zk in PRZYKLADY_ZK],
)
def test_przyklad_zk_zwolnienie_kwotowe(
    nr: str, cechy: Cechy, miesiac: Okres, zasilek: Decimal | None, wynik: str, przepis: str
) -> None:
    dane = DaneZwolnienia(miesiac, None, StopienNiepelnosprawnosci.BRAK, zasilek, None, None)
    ob = policz(ZDROWOTNA_ZWOLNIENIE_KWOTOWE, dane, cechy=cechy, na_dzien=miesiac.do, przepisy=PRZEPISY)
    assert ob.ustalenie("zwolnienie").wartosc == (wynik == TAK)
    assert ob.ustalenie("zwolnienie_przepis").wartosc == przepis


def test_przyklad_zk04_bez_zasilku_zwolnienie_kwotowe_nie_ocenia_swiadczenia() -> None:
    miesiac = _miesiac(2026, 5)
    dane = DaneZwolnienia(miesiac, Decimal("2500"), StopienNiepelnosprawnosci.BRAK, None, None, Decimal("100"))
    ob = policz(ZDROWOTNA_ZWOLNIENIE_KWOTOWE, dane, cechy=JDG_SKALA, na_dzien=miesiac.do, przepisy=PRZEPISY)
    assert ob.ustalenie("zwolnienie").wartosc is False
    assert ob.ustalenie("zwolnienie_przepis").wartosc == BRAK_PRZEPISU


# Wiersze K z opisu: nr, cechy, miesiąc, zwolniony, podstawa i składka w zł.
PRZYKLADY_K: tuple[tuple[str, Cechy, Okres, bool, str, str], ...] = (
    ("K01", JDG_SKALA, _miesiac(2026, 5), False, "6921.48", "622.93"),
    ("K02", JDG_SKALA, _miesiac(2025, 12), False, "6411.89", "577.07"),
    ("K03", JDG_SKALA, _miesiac(2026, 1), False, "6921.48", "622.93"),
    ("K04", SPOLKA_ZOO, _miesiac(2026, 5), False, "9228.64", "830.58"),
    ("K05", SPOLKA_ZOO, _miesiac(2025, 12), False, "8549.18", "769.43"),
    ("K06", JDG_SKALA, _miesiac(2026, 5), True, "0", "0"),
    ("K08", JDG_SKALA, _miesiac(2025, 1), False, "6411.89", "577.07"),
)


@pytest.mark.parametrize(
    ("nr", "cechy", "miesiac", "zwolniony", "podstawa", "skladka"),
    PRZYKLADY_K,
    ids=[k[0] for k in PRZYKLADY_K],
)
def test_przyklad_k_skladka_kwotowa(
    nr: str, cechy: Cechy, miesiac: Okres, zwolniony: bool, podstawa: str, skladka: str
) -> None:
    dane = DaneKwotowe(miesiac, zwolniony, UST_9A if zwolniony else "")
    ob = policz(ZDROWOTNA_KWOTOWA, dane, cechy=cechy, na_dzien=miesiac.do, przepisy=PRZEPISY)
    assert ob.kwota("podstawa_zdrowotna").wartosc == Decimal(podstawa)
    assert ob.kwota("skladka_zdrowotna").wartosc == Decimal(skladka)


def test_przyklad_k06_zwolniony_wpisuje_powod_do_zera() -> None:
    dane = DaneKwotowe(_miesiac(2026, 5), True, UST_9A)
    ob = policz(ZDROWOTNA_KWOTOWA, dane, cechy=JDG_SKALA, na_dzien=date(2026, 5, 31), przepisy=PRZEPISY)
    assert ob.kwota("skladka_zdrowotna").wzor == UST_9A


def test_przyklad_k07_brak_przecietnego_na_styczen_2027() -> None:
    dane = DaneKwotowe(_miesiac(2027, 1), False, "")
    with pytest.raises(Odmowa) as blad:
        policz(ZDROWOTNA_KWOTOWA, dane, cechy=JDG_SKALA, na_dzien=date(2027, 1, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_wartosci"
