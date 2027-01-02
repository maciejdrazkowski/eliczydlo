"""Składka miesięczna właściciela na skali i podatku liniowym (art. 79a ust. 1, 81 ust. 2c i 2d, 82 ust. 10).

Przykłady M są przepisane z opisu kroku N07-3-3. Oczekiwane wyniki nie są liczone kodem, który testujemy.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from eliczydlo.moduly.zus.dane_zdrowotna import DaneSkladkiDochodowej, MiesiacDochodu
from eliczydlo.moduly.zus.reguly_zdrowotna import ZDROWOTNA_MIESIAC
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
WSPOLNIK_LINIOWY = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.CZYNNY,
)


def _m(
    rok: int,
    miesiac: int,
    *,
    przychody: str = "0",
    koszty: str = "0",
    remanent: str = "0",
    zbycie_przychody: str = "0",
    zbycie_koszty: str = "0",
    odpisy: str = "0",
    zawieszenie_przychody: str = "0",
    zawieszenie_koszty: str = "0",
    bez_podatku_przychody: str = "0",
    bez_podatku_koszty: str = "0",
    inne_przychody: str = "0",
    inne_koszty: str = "0",
    skladki: str = "0",
    zwolniony: bool = False,
) -> MiesiacDochodu:
    return MiesiacDochodu(
        miesiac=Okres.miesiac(rok, miesiac),
        przychody=Decimal(przychody),
        koszty=Decimal(koszty),
        roznica_remanentu=Decimal(remanent),
        przychody_zbycia=Decimal(zbycie_przychody),
        koszty_zbycia=Decimal(zbycie_koszty),
        odpisy_sprzed_2022=Decimal(odpisy),
        przychody_zawieszenia=Decimal(zawieszenie_przychody),
        koszty_zawieszenia=Decimal(zawieszenie_koszty),
        przychody_bez_podatku=Decimal(bez_podatku_przychody),
        koszty_bez_podatku=Decimal(bez_podatku_koszty),
        inne_przychody=Decimal(inne_przychody),
        inne_koszty=Decimal(inne_koszty),
        skladki=Decimal(skladki),
        zwolniony=zwolniony,
    )


@dataclass(frozen=True)
class Przyklad:
    nr: str
    cechy: Cechy
    miesiac: Okres
    miesiace: tuple[MiesiacDochodu, ...]
    podstawa: str
    skladka: str
    limit: str | None = None
    zwolniony: bool = False
    powod: str = ""


def _policz(p: Przyklad) -> Obliczenie:
    dane = DaneSkladkiDochodowej(
        miesiac=p.miesiac,
        miesiace=p.miesiace,
        limit_zaliczki=None if p.limit is None else Decimal(p.limit),
        zwolniony=p.zwolniony,
        powod_zwolnienia=p.powod,
    )
    return policz(ZDROWOTNA_MIESIAC, dane, cechy=p.cechy, na_dzien=p.miesiac.do, przepisy=PRZEPISY)


def _okres(rok: int, miesiac: int) -> Okres:
    return Okres.miesiac(rok, miesiac)


# Wiersze M z opisu kroku N07-3-3. Podstawa i składka są z opisu, nie z kodu.
PRZYKLADY_M: tuple[Przyklad, ...] = (
    Przyklad(
        "M01", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000", skladki="1000"),),
        "11000.00", "990.00",
    ),
    Przyklad(
        "M02", JDG_SKALA, _okres(2026, 4),
        (
            _m(2026, 1, przychody="20000", koszty="10000"),
            _m(2026, 2, przychody="4000", koszty="10000"),
            _m(2026, 3, przychody="30000", koszty="12000"),
        ),
        "12000.00", "1080.00",
    ),
    Przyklad(
        "M03", JDG_LINIOWY, _okres(2026, 4),
        (
            _m(2026, 1, przychody="20000", koszty="10000"),
            _m(2026, 2, przychody="4000", koszty="10000"),
            _m(2026, 3, przychody="30000", koszty="12000"),
        ),
        "12000.00", "588.00",
    ),
    Przyklad("M04", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="4806"),), "4806.00", "432.54"),
    Przyklad("M05", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="4805.99"),), "4806.00", "432.54"),
    Przyklad("M06", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="4806.01"),), "4806.01", "432.54"),
    Przyklad(
        "M07", JDG_LINIOWY, _okres(2027, 1), (_m(2026, 12, przychody="1000", koszty="1000"),), "4806.00", "432.54",
    ),
    Przyklad(
        "M08", JDG_LINIOWY, _okres(2027, 2), (_m(2027, 1, przychody="1000", koszty="1000"),), "4950.00", "445.50",
    ),
    Przyklad(
        "M09", JDG_SKALA, _okres(2025, 1),
        (_m(2024, 12, przychody="15000", zbycie_przychody="10000"),),
        "15000.00", "1350.00",
    ),
    Przyklad(
        "M10", JDG_SKALA, _okres(2025, 2),
        (_m(2025, 1, przychody="15000", zbycie_przychody="10000"),),
        "5000.00", "450.00",
    ),
    Przyklad(
        "M11", JDG_SKALA, _okres(2026, 4),
        (_m(2026, 3, przychody="20000", koszty="5000", zawieszenie_przychody="8000", zawieszenie_koszty="1000"),),
        "8000.00", "720.00",
    ),
    Przyklad(
        "M12", JDG_SKALA, _okres(2026, 4),
        (
            _m(2026, 2, przychody="50000", skladki="900", zwolniony=True),
            _m(2026, 3, przychody="9000"),
        ),
        "9000.00", "810.00",
    ),
    Przyklad(
        "M13", JDG_SKALA, _okres(2026, 4),
        (_m(2026, 3, przychody="10000", koszty="12000", remanent="9000"),),
        "7000.00", "630.00",
    ),
    Przyklad(
        "M14", JDG_SKALA, _okres(2027, 2),
        (_m(2027, 1, przychody="30000", koszty="10000", bez_podatku_przychody="12000", bez_podatku_koszty="5000"),),
        "13000.00", "1170.00",
    ),
    Przyklad(
        "M15", JDG_SKALA, _okres(2026, 4),
        (_m(2026, 3, przychody="6000", koszty="2000", inne_przychody="5000", inne_koszty="1000"),),
        "8000.00", "720.00",
    ),
    Przyklad(
        "M16", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000", skladki="1000"),),
        "11000.00", "700.00", limit="700",
    ),
    Przyklad(
        "M17", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000", skladki="1000"),),
        "11000.00", "990.00", limit="991",
    ),
    Przyklad("M18", JDG_SKALA, _okres(2026, 6), (), "4806.00", "432.54"),
    Przyklad("M19", JDG_SKALA, _okres(2025, 2), (), "3499.50", "314.96"),
    Przyklad("M20", JDG_SKALA, _okres(2025, 1), (), "4242.00", "381.78"),
    Przyklad("M21", JDG_LINIOWY, _okres(2026, 1), (), "3499.50", "314.96"),
    Przyklad("M22", JDG_LINIOWY, _okres(2026, 2), (), "4806.00", "432.54"),
    Przyklad("M23", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="5000.50"),), "5000.50", "450.05"),
    Przyklad("M24", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="5000.49"),), "5000.49", "450.04"),
    Przyklad(
        "M25", JDG_SKALA, _okres(2026, 4), (), "0.00", "0.00",
        zwolniony=True, powod="art. 82 ust. 8 pkt 1",
    ),
    Przyklad(
        "M28", WSPOLNIK_LINIOWY, _okres(2026, 4), (_m(2026, 3, przychody="12000", koszty="2000"),),
        "10000.00", "490.00",
    ),
    Przyklad(
        "M29", JDG_SKALA, _okres(2025, 1),
        (
            _m(
                2024, 12, przychody="60000", koszty="25000", zbycie_przychody="50000", zbycie_koszty="20000",
                odpisy="10000",
            ),
        ),
        "25000.00", "2250.00",
    ),
    Przyklad("M30", JDG_LINIOWY, _okres(2027, 1), (), "4806.00", "432.54"),
    Przyklad(
        "M31", JDG_SKALA, _okres(2026, 4), (_m(2026, 3, przychody="12000", koszty="2000"),),
        "10000.00", "900.00",
    ),
)


@pytest.mark.parametrize("przyklad", PRZYKLADY_M, ids=lambda p: p.nr)
def test_przyklad_m_podstawa_i_skladka(przyklad: Przyklad) -> None:
    ob = _policz(przyklad)
    assert ob.kwota("podstawa_zdrowotna").wartosc == Decimal(przyklad.podstawa)
    assert ob.kwota("skladka_zdrowotna").wartosc == Decimal(przyklad.skladka)


def test_m26_ryczalt_nie_liczy_sie_od_dochodu() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            ZDROWOTNA_MIESIAC,
            DaneSkladkiDochodowej(_okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000", skladki="1000"),), None, False, ""),
            cechy=JDG_RYCZALT,
            na_dzien=_okres(2026, 4).do,
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "zus.zdrowotna_od_przychodu"


def test_m27_spolka_z_oo_nie_placi_skladki_wlasciciela() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            ZDROWOTNA_MIESIAC,
            DaneSkladkiDochodowej(_okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000", skladki="1000"),), None, False, ""),
            cechy=SPOLKA_ZOO,
            na_dzien=_okres(2026, 4).do,
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "zus.zdrowotna_nie_firma"


def test_limit_zaliczki_przy_liniowym_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        policz(
            ZDROWOTNA_MIESIAC,
            DaneSkladkiDochodowej(_okres(2026, 4), (_m(2026, 3, przychody="20000", koszty="8000"),), Decimal("700"), False, ""),
            cechy=JDG_LINIOWY,
            na_dzien=_okres(2026, 4).do,
            przepisy=PRZEPISY,
        )
