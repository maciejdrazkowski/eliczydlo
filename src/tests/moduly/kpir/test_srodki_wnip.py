"""Stawka WNiP, prawa do lokalu użytkowego i wartość firmy w KPiR (N03-3-3).

Każdy przykład W-01 do W-16 i F-01 do F-07 z opisu kroku ma osobny przypadek testowy. Oczekiwane wartości są
przepisane z opisu, a nie liczone przez testowaną funkcję. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_srodki import RodzajWnip, SposobPowstania
from eliczydlo.moduly.kpir.dane_srodki_wnip import DaneWartosciFirmy, DaneWnip
from eliczydlo.moduly.kpir.reguly import KODY_ODMOW
from eliczydlo.moduly.kpir.reguly_srodki_wnip import WYBOR_STAWKI_WNIP, WYBOR_WARTOSCI_FIRMY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
DZIEN = date(2027, 1, 2)
KPIR_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
RYCZALT_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)
ZOO_CIT = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _stawka(
    rodzaj: RodzajWnip,
    *,
    okres: int | None = None,
    umowa: int | None = None,
    z_22g_10: bool | None = None,
    cechy: Cechy = KPIR_JDG,
    dzien: date = DZIEN,
) -> Obliczenie:
    dane = DaneWnip(
        rodzaj=rodzaj,
        okres_miesiecy=okres,
        okres_umowy_miesiecy=umowa,
        wartosc_z_22g_10=z_22g_10,
        data_nabycia=date(2026, 6, 1),
    )
    return policz(WYBOR_STAWKI_WNIP, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _wartosc_firmy(sposob: SposobPowstania, dzien: date, cechy: Cechy = KPIR_JDG) -> object:
    dane = DaneWartosciFirmy(sposob_powstania_firmy=sposob)
    return policz(WYBOR_WARTOSCI_FIRMY, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY).ustalenie(
        "amortyzowana"
    ).wartosc


@pytest.mark.parametrize(
    ("rodzaj", "okres", "umowa", "oczekiwana"),
    [
        pytest.param(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, 24, None, "0.5", id="W-01"),
        pytest.param(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, 25, None, "0.48", id="W-03"),
        pytest.param(RodzajWnip.FILMY_EMISJA, 24, 24, "0.5", id="W-04"),
        pytest.param(RodzajWnip.FILMY_EMISJA, 23, 23, "0.5217391304347826086956521739", id="W-05"),
        pytest.param(RodzajWnip.FILMY_EMISJA, 24, 25, "0.5", id="W-06"),
        pytest.param(RodzajWnip.PRACE_ROZWOJOWE, 12, None, "1", id="W-07"),
        pytest.param(RodzajWnip.POZOSTALE, 60, None, "0.2", id="W-09"),
        pytest.param(RodzajWnip.WARTOSC_FIRMY, 60, None, "0.2", id="W-11"),
    ],
)
def test_stawka_wnip_z_okresu(rodzaj: RodzajWnip, okres: int, umowa: int | None, oczekiwana: str) -> None:
    assert _stawka(rodzaj, okres=okres, umowa=umowa).kwota("stawka").wartosc == Decimal(oczekiwana)


def test_w02_oprogramowanie_23_miesiace_odmowa_okres_za_krotki() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, okres=23)
    assert wyjatek.value.kod == "kpir.okres_za_krotki"
    assert wyjatek.value.pole == "okres_miesiecy"


def test_w04_umowa_rowna_minimum_nie_jest_krotsza() -> None:
    assert _stawka(RodzajWnip.FILMY_EMISJA, okres=24, umowa=24).ustalenie("umowa_krotsza").wartosc is False


def test_w05_umowa_krotsza_zastepuje_minimum() -> None:
    assert _stawka(RodzajWnip.FILMY_EMISJA, okres=23, umowa=23).ustalenie("umowa_krotsza").wartosc is True


def test_w08_prace_rozwojowe_11_miesiecy_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.PRACE_ROZWOJOWE, okres=11)
    assert wyjatek.value.kod == "kpir.okres_za_krotki"


def test_w10_pozostale_59_miesiecy_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.POZOSTALE, okres=59)
    assert wyjatek.value.kod == "kpir.okres_za_krotki"


def test_w12_lokal_bez_wzoru_z_22g_ust_10_daje_2_5_procent() -> None:
    wynik = _stawka(RodzajWnip.SPOLDZIELCZE_LOKAL_UZYTKOWY, z_22g_10=False)
    assert wynik.kwota("stawka").wartosc == Decimal("0.025")


def test_w13_lokal_z_wzorem_z_22g_ust_10_daje_1_5_procent() -> None:
    wynik = _stawka(RodzajWnip.SPOLDZIELCZE_LOKAL_UZYTKOWY, z_22g_10=True)
    assert wynik.kwota("stawka").wartosc == Decimal("0.015")


def test_w14_lokal_bez_odpowiedzi_odmowa_brak_sposobu_wyceny() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.SPOLDZIELCZE_LOKAL_UZYTKOWY, z_22g_10=None)
    assert wyjatek.value.kod == "kpir.brak_sposobu_wyceny"
    assert wyjatek.value.pole == "wartosc_z_22g_10"


def test_w15_oprogramowanie_bez_okresu_odmowa_brak_okresu_wnip() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, okres=None)
    assert wyjatek.value.kod == "kpir.brak_okresu_wnip"
    assert wyjatek.value.pole == "okres_miesiecy"


def test_w16_ryczalt_oprogramowanie_24_miesiace_daje_0_5() -> None:
    wynik = _stawka(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, okres=24, cechy=RYCZALT_JDG)
    assert wynik.kwota("stawka").wartosc == Decimal("0.5")


def test_spolka_zoo_dostaje_odmowe_spolka_cit() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, okres=24, cechy=ZOO_CIT)
    assert wyjatek.value.kod == "kpir.spolka_cit"


def test_stawka_przed_dniem_pierwszego_przepisu_odmowa_brak_reguly() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _stawka(RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE, okres=24, dzien=date(2024, 2, 8))
    assert wyjatek.value.kod == "przepisy.brak_reguly"


def test_kody_odmow_stawki_sa_w_rejestrze() -> None:
    assert {"kpir.brak_sposobu_wyceny", "kpir.brak_okresu_wnip", "kpir.okres_za_krotki"} <= set(KODY_ODMOW)


@pytest.mark.parametrize(
    ("sposob", "dzien", "cechy", "oczekiwana"),
    [
        pytest.param(SposobPowstania.KUPNO, date(2026, 12, 31), KPIR_JDG, True, id="F-01"),
        pytest.param(SposobPowstania.KUPNO, date(2027, 1, 1), KPIR_JDG, True, id="F-02"),
        pytest.param(
            SposobPowstania.ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO, date(2026, 12, 31), KPIR_JDG, True,
            id="F-03",
        ),
        pytest.param(
            SposobPowstania.ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO, date(2027, 1, 1), KPIR_JDG, False,
            id="F-04",
        ),
        pytest.param(SposobPowstania.PRZENIESIENIE_Z_UE_OPODATKOWANE, date(2027, 1, 1), KPIR_JDG, True, id="F-05"),
        pytest.param(SposobPowstania.INNY, date(2026, 12, 31), KPIR_JDG, False, id="F-06"),
        pytest.param(SposobPowstania.KUPNO, date(2026, 12, 31), RYCZALT_JDG, True, id="F-07"),
    ],
)
def test_wartosc_firmy_amortyzowana(sposob: SposobPowstania, dzien: date, cechy: Cechy, oczekiwana: bool) -> None:
    assert _wartosc_firmy(sposob, dzien, cechy) is oczekiwana


def test_wartosc_firmy_spolki_zoo_dostaje_odmowe_spolka_cit() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wartosc_firmy(SposobPowstania.KUPNO, DZIEN, ZOO_CIT)
    assert wyjatek.value.kod == "kpir.spolka_cit"
