"""Terminy oświadczeń ryczałtu: punkty „Przyjęcie” N02-1-9 (O1 do O10).

Przepisy są z `wczytaj()`, więc termin z `przepisy/dane/ryczalt.toml` jest sprawdzany tam, gdzie leży.
Oczekiwane daty i skutki są przepisane z opisu kroku, a nie policzone funkcją testowaną.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ryczalt.dane_oswiadczenia import DaneOswiadczenia, RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.reguly_oswiadczenia import TERMIN_OSWIADCZENIA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
# Jednoosobowa działalność na ryczałcie i na skali. Status VAT nie zmienia terminu oświadczenia.
RYCZALT_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)
SKALA_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _wynik(
    rodzaj: RodzajOswiadczenia,
    pierwszy: date,
    zlozono: date | None = None,
    rozpoczyna: bool = False,
    cechy: Cechy = RYCZALT_JDG,
) -> Obliczenie:
    dane = DaneOswiadczenia(rodzaj=rodzaj, pierwszy_przychod=pierwszy, zlozono=zlozono, rozpoczyna=rozpoczyna)
    return policz(TERMIN_OSWIADCZENIA, dane, cechy=cechy, na_dzien=pierwszy, przepisy=PRZEPISY)


def test_o1_ryczalt_rozpoczyna_termin_w_sobote_przechodzi_na_poniedzialek() -> None:
    # Pierwszy przychód 15.01.2027: termin 20.02.2027 to sobota, więc przechodzi na 22.02.2027.
    przed = _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 1, 15), date(2027, 2, 21), rozpoczyna=True)
    w_dniu = _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 1, 15), date(2027, 2, 22), rozpoczyna=True)
    po = _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 1, 15), date(2027, 2, 23), rozpoczyna=True)
    assert przed.ustalenie("termin.ustawowy").wartosc == date(2027, 2, 20)
    assert przed.ustalenie("termin").wartosc == date(2027, 2, 22)
    assert przed.ustalenie("skutek").wartosc == "przyjete"
    assert w_dniu.ustalenie("skutek").wartosc == "przyjete"
    assert po.ustalenie("skutek").wartosc == "zasady_ogolne"


def test_o2_termin_zalezy_od_grudnia_pierwszego_przychodu() -> None:
    assert _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 11, 30)).ustalenie("termin").wartosc == date(2027, 12, 20)
    assert _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 12, 1)).ustalenie("termin").wartosc == date(2027, 12, 31)


def test_o3_malzonkowie_w_grudniu_maja_termin_31_12() -> None:
    wynik = _wynik(RodzajOswiadczenia.MALZONKOWIE, date(2027, 12, 10))
    assert wynik.ustalenie("termin").wartosc == date(2027, 12, 31)


def test_o4_rezygnacja_w_terminie_przyjeta_a_po_terminie_bez_zmiany() -> None:
    w_terminie = _wynik(RodzajOswiadczenia.REZYGNACJA, date(2027, 1, 15), date(2027, 2, 22))
    po_terminie = _wynik(RodzajOswiadczenia.REZYGNACJA, date(2027, 1, 15), date(2027, 2, 23))
    assert w_terminie.ustalenie("skutek").wartosc == "przyjete"
    assert po_terminie.ustalenie("skutek").wartosc == "bez_zmiany"


def test_o5_ryczalt_bez_rozpoczecia_po_terminie_bez_zmiany() -> None:
    wynik = _wynik(RodzajOswiadczenia.RYCZALT, date(2027, 1, 15), date(2027, 2, 23), rozpoczyna=False)
    assert wynik.ustalenie("skutek").wartosc == "bez_zmiany"


def test_o6_malzonkowie_w_terminie_przyjeci_a_po_terminie_bez_zmiany() -> None:
    w_terminie = _wynik(RodzajOswiadczenia.MALZONKOWIE, date(2027, 1, 15), date(2027, 2, 22))
    po_terminie = _wynik(RodzajOswiadczenia.MALZONKOWIE, date(2027, 1, 15), date(2027, 2, 23))
    assert w_terminie.ustalenie("skutek").wartosc == "przyjete"
    assert po_terminie.ustalenie("skutek").wartosc == "bez_zmiany"


def test_o7_rezygnacja_malzonkow_w_terminie_przyjeta() -> None:
    wynik = _wynik(RodzajOswiadczenia.MALZONKOWIE_REZYGNACJA, date(2027, 1, 15), date(2027, 2, 22))
    assert wynik.ustalenie("skutek").wartosc == "przyjete"


def test_o8_ryczalt_w_2025_termin_20_02_2025() -> None:
    wynik = _wynik(RodzajOswiadczenia.RYCZALT, date(2025, 1, 15))
    assert wynik.ustalenie("termin").wartosc == date(2025, 2, 20)


def test_o9_malzonkowie_w_2025_termin_20_02_2025() -> None:
    wynik = _wynik(RodzajOswiadczenia.MALZONKOWIE, date(2025, 1, 15))
    assert wynik.ustalenie("termin").wartosc == date(2025, 2, 20)


def test_o10_firma_na_skali_sklada_ryczalt_w_terminie_grudniowym() -> None:
    wynik = _wynik(
        RodzajOswiadczenia.RYCZALT,
        date(2027, 12, 1),
        date(2027, 12, 31),
        cechy=SKALA_JDG,
    )
    assert wynik.ustalenie("termin").wartosc == date(2027, 12, 31)
    assert wynik.ustalenie("skutek").wartosc == "przyjete"
