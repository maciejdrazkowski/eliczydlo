"""Sprzedaż po likwidacji (N03-2-13): wartości z przykładów sprzedaz_po_likwidacji 001 do 007 w moduly/N03-kpir-srodki-2z3."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.kpir.dane_srodki import DaneSprzedazy
from eliczydlo.moduly.kpir.reguly_likwidacja import WYBOR_SPRZEDAZY_PO_LIKWIDACJI
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.CZYNNY,
)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.CZYNNY,
)


def _sprzedaj(
    zbycie: date,
    likwidacja: date | None = date(2026, 6, 30),
    z_likwidacji_spolki: bool = False,
    cechy: Cechy = JDG_KPIR,
) -> Obliczenie:
    dane = DaneSprzedazy(
        data_zbycia=zbycie,
        data_likwidacji=likwidacja,
        otrzymany_z_likwidacji_spolki=z_likwidacji_spolki,
    )
    return policz(WYBOR_SPRZEDAZY_PO_LIKWIDACJI, dane, cechy=cechy, na_dzien=zbycie, przepisy=PRZEPISY)


def test_sprzedaz_001_dzien_przed_likwidacja_wymaga_ksiegi() -> None:
    o = _sprzedaj(date(2026, 6, 29))
    assert o.ustalenie("po_likwidacji").wartosc is False
    assert o.ustalenie("wymaga_ksiegi").wartosc is True


def test_sprzedaz_002_dzien_likwidacji_nie_jest_po_niej() -> None:
    o = _sprzedaj(date(2026, 6, 30))
    assert o.ustalenie("po_likwidacji").wartosc is False
    assert o.ustalenie("wymaga_ksiegi").wartosc is True


def test_sprzedaz_003_dzien_po_likwidacji_nie_wymaga_ksiegi() -> None:
    o = _sprzedaj(date(2026, 7, 1))
    assert o.ustalenie("po_likwidacji").wartosc is True
    assert o.ustalenie("wymaga_ksiegi").wartosc is False


def test_sprzedaz_004_dzialalnosc_trwa_wymaga_ksiegi() -> None:
    o = _sprzedaj(date(2026, 7, 1), likwidacja=None)
    assert o.ustalenie("wymaga_ksiegi").wartosc is True
    with pytest.raises(KeyError):
        o.ustalenie("po_likwidacji")


def test_sprzedaz_005_skladnik_z_likwidacji_spolki_po_likwidacji_nie_wymaga_ksiegi() -> None:
    o = _sprzedaj(date(2026, 7, 1), z_likwidacji_spolki=True)
    assert o.ustalenie("po_likwidacji").wartosc is True
    assert o.ustalenie("wymaga_ksiegi").wartosc is False


def test_sprzedaz_007_skladnik_z_likwidacji_spolki_bez_likwidacji_wlasnej_nie_wymaga_ksiegi() -> None:
    o = _sprzedaj(date(2026, 7, 1), likwidacja=None, z_likwidacji_spolki=True)
    assert o.ustalenie("wymaga_ksiegi").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("po_likwidacji")


def test_sprzedaz_006_ryczalt_to_odmowa_nie_prowadzi_kpir() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _sprzedaj(date(2026, 7, 1), cechy=JDG_RYCZALT)
    assert wyjatek.value.kod == "kpir.nie_prowadzi_kpir"
