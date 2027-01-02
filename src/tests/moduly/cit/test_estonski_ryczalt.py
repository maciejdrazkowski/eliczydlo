"""Stawka, ryczałt okresu i rozdysponowanie po wyjściu z ryczałtu: wartości z opisu przykładów wpisane na stałe.

Oczekiwane wartości nie są liczone tą samą funkcją, co sprawdzana reguła.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import (
    DaneRozdysponowania,
    DaneRyczaltu,
    DaneStawki,
    KwotyZagraniczne,
    PodstawaRyczaltu,
    StatusStawki,
)
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik
from eliczydlo.moduly.cit.reguly_estonski_ryczalt import (
    WYBOR_ESTONSKI_ROZDYSPONOWANIE,
    WYBOR_ESTONSKI_RYCZALT,
    WYBOR_ESTONSKI_STAWKA,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
NA_31_12_2026 = date(2026, 12, 31)
NA_31_12_2027 = date(2027, 12, 31)
KURS = Decimal("4.26")
ZERO = KwotyZagraniczne(Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0))


def _maly(przychod: str) -> DaneMalyPodatnik:
    return DaneMalyPodatnik(przychod_z_vat_poprzedni_rok=Decimal(przychod), kurs_euro=KURS)


# Stawka 10 % ma przychód pod limitem małego podatnika, a 20 % powyżej limitu, więc status zgadza się z kwotą.
STAWKA_10 = DaneStawki(StatusStawki.MALY, _maly("8519999"))
STAWKA_20 = DaneStawki(StatusStawki.POZOSTALY, _maly("8520001"))


def _wynik[D](wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_ESTONSKA, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


def _wartosc(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return obliczenie.kwota(klucz).wartosc


def _zagraniczne(
    zw: str = "0", koszty: str = "0", podatek_zw: str = "0", pozostale: str = "0", podatek_pozostale: str = "0",
) -> KwotyZagraniczne:
    return KwotyZagraniczne(
        zagraniczne_zwolnione=Decimal(zw),
        koszty_zagranicznych_zwolnionych=Decimal(koszty),
        podatek_od_zwolnionych=Decimal(podatek_zw),
        zagraniczne_pozostale=Decimal(pozostale),
        podatek_od_pozostalych=Decimal(podatek_pozostale),
    )


def _pozycja(
    podstawa: PodstawaRyczaltu,
    dochod: str,
    stawka: DaneStawki,
    zysk: str | None = None,
    dochod_podzielony: str | None = None,
    zagraniczne: KwotyZagraniczne = ZERO,
    zaliczka: str = "0",
) -> DaneRyczaltu:
    # Przy podziale cały dochód jest podzielony, chyba że przykład podaje część z pozycji podzielonego zysku.
    if dochod_podzielony is not None:
        podzielony = Decimal(dochod_podzielony)
    elif podstawa is PodstawaRyczaltu.PODZIAL:
        podzielony = Decimal(dochod)
    else:
        podzielony = Decimal(0)
    return DaneRyczaltu(
        podstawa=podstawa,
        dochod=Decimal(dochod),
        dochod_podzielony=podzielony,
        zysk_netto_roku=None if zysk is None else Decimal(zysk),
        zagraniczne=zagraniczne,
        ryczalt_od_zaliczki=Decimal(zaliczka),
        stawka=stawka,
    )


def _rozdysponowanie_domyslne() -> DaneRozdysponowania:
    return DaneRozdysponowania(
        rok_od=date(2027, 1, 1),
        wyplata=Decimal("30000"),
        wskazane_w_uchwale_sprzed=Decimal(0),
        inne_zyski_dostepne=Decimal(0),
        wykazane_z_ryczaltu=None,
        dochod_pozostaly=Decimal("100000"),
        ryczalt_od_calego_zysku=Decimal("10000"),
        ryczalty_dotad=Decimal(0),
        stawka=STAWKA_10,
    )


ROZDYSPONOWANIE_DOMYSLNE = _rozdysponowanie_domyslne()


@pytest.mark.parametrize(
    ("dane", "oczekiwana"),
    [
        pytest.param(DaneStawki(StatusStawki.MALY, _maly("8519999")), "0.10", id="001"),
        pytest.param(DaneStawki(StatusStawki.MALY, _maly("8520000")), "0.10", id="002"),
        pytest.param(DaneStawki(StatusStawki.POZOSTALY, _maly("8520001")), "0.20", id="003"),
        pytest.param(DaneStawki(StatusStawki.ROZPOCZYNAJACY, None), "0.10", id="004"),
        pytest.param(DaneStawki(StatusStawki.MALY, None), "0.10", id="007"),
        pytest.param(DaneStawki(StatusStawki.POZOSTALY, None), "0.20", id="008"),
    ],
)
def test_stawka_przyklad(dane: DaneStawki, oczekiwana: str) -> None:
    assert _wartosc(_wynik(WYBOR_ESTONSKI_STAWKA, dane, NA_31_12_2026), "stawka") == Decimal(oczekiwana)


@pytest.mark.parametrize(
    "dane",
    [
        pytest.param(DaneStawki(StatusStawki.MALY, _maly("8520001")), id="005"),
        pytest.param(DaneStawki(StatusStawki.POZOSTALY, _maly("8520000")), id="006"),
    ],
)
def test_stawka_status_niezgodny_przyklad(dane: DaneStawki) -> None:
    with pytest.raises(Odmowa) as blad:
        _wynik(WYBOR_ESTONSKI_STAWKA, dane, NA_31_12_2026)
    assert blad.value.kod == "cit.status_niezgodny"
    assert blad.value.pole == "status"


@pytest.mark.parametrize(
    ("dane", "oczekiwane"),
    [
        pytest.param(
            _pozycja(PodstawaRyczaltu.PODZIAL, "100000", STAWKA_10, zysk="100000"),
            {"ryczalt": "10000"},
            id="001",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.PODZIAL, "100000", STAWKA_10, zysk="100000", zaliczka="4000"),
            {"ryczalt": "6000", "ryczalt_od_podzielonego_zysku": "10000"},
            id="002",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.PODZIAL, "50000", STAWKA_10, zysk="100000", zaliczka="4000"),
            {"ryczalt": "3000", "zaliczka_do_przeniesienia": "2000"},
            id="003",
        ),
        pytest.param(
            _pozycja(
                PodstawaRyczaltu.PODZIAL, "100000", STAWKA_20, zysk="200000",
                zagraniczne=_zagraniczne(zw="20000", koszty="5000", podatek_zw="1000"),
            ),
            {"podstawa": "93000", "ryczalt": "18600"},
            id="004",
        ),
        pytest.param(
            _pozycja(
                PodstawaRyczaltu.PODZIAL, "100000", STAWKA_10, zysk="100000",
                zagraniczne=_zagraniczne(pozostale="10000", podatek_pozostale="2000"),
            ),
            {"podstawa": "102000", "odliczenie_zagraniczne": "1000", "ryczalt": "9200"},
            id="005",
        ),
        pytest.param(
            _pozycja(
                PodstawaRyczaltu.PODZIAL, "100000", STAWKA_10, zysk="100000",
                zagraniczne=_zagraniczne(pozostale="10000", podatek_pozostale="500"),
            ),
            {"podstawa": "100500", "odliczenie_zagraniczne": "500", "ryczalt": "9550"},
            id="006",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.MIESIECZNA, "1244.49", STAWKA_10),
            {"podstawa": "1244", "ryczalt": "124"},
            id="007",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.MIESIECZNA, "1244.50", STAWKA_10),
            {"podstawa": "1245", "ryczalt": "125"},
            id="008",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.ZALICZKA, "40000", STAWKA_10),
            {"ryczalt": "4000", "ryczalt_od_podzielonego_zysku": "4000"},
            id="009",
        ),
        pytest.param(_pozycja(PodstawaRyczaltu.ZMIANA_WARTOSCI, "40", STAWKA_20), {"ryczalt": "8"}, id="010"),
        pytest.param(_pozycja(PodstawaRyczaltu.NIEUJAWNIONE, "4500", STAWKA_10), {"ryczalt": "450"}, id="011"),
        pytest.param(_pozycja(PodstawaRyczaltu.ZYSK_NETTO, "45000", STAWKA_10), {"ryczalt": "4500"}, id="012"),
        pytest.param(
            _pozycja(PodstawaRyczaltu.PODZIAL, "10000", STAWKA_10, zysk="10000", zagraniczne=_zagraniczne(zw="20000")),
            {"ryczalt": "0"},
            id="014",
        ),
        pytest.param(
            _pozycja(PodstawaRyczaltu.PODZIAL, "100000", STAWKA_10, zysk="100000", dochod_podzielony="60000"),
            {"ryczalt": "10000", "ryczalt_od_podzielonego_zysku": "6000"},
            id="015",
        ),
    ],
)
def test_ryczalt_przyklad(dane: DaneRyczaltu, oczekiwane: dict[str, str]) -> None:
    obliczenie = _wynik(WYBOR_ESTONSKI_RYCZALT, dane, NA_31_12_2026)
    for klucz, wartosc in oczekiwane.items():
        assert _wartosc(obliczenie, klucz) == Decimal(wartosc), klucz


def test_ryczalt_podzial_bez_zysku_roku_przyklad() -> None:
    with pytest.raises(Odmowa) as blad:
        _wynik(WYBOR_ESTONSKI_RYCZALT, _pozycja(PodstawaRyczaltu.PODZIAL, "1000", STAWKA_10), NA_31_12_2026)
    assert blad.value.kod == "cit.estonski_brak_zysku_roku"
    assert blad.value.pole == "zysk_netto_roku"


@pytest.mark.parametrize(
    ("dane", "na_dzien", "oczekiwane"),
    [
        pytest.param(
            replace(
                ROZDYSPONOWANIE_DOMYSLNE, rok_od=date(2026, 12, 31), inne_zyski_dostepne=Decimal("20000"),
            ),
            NA_31_12_2026,
            {"ryczalt": "1000", "z_ryczaltu": "10000"},
            id="001",
        ),
        pytest.param(ROZDYSPONOWANIE_DOMYSLNE, NA_31_12_2027, {"ryczalt": "3000"}, id="002"),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, wskazane_w_uchwale_sprzed=Decimal("12000")),
            NA_31_12_2027,
            {"ryczalt": "1800"},
            id="003",
        ),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, rok_od=date(2026, 12, 31), wykazane_z_ryczaltu=Decimal("25000")),
            NA_31_12_2026,
            {"ryczalt": "2500"},
            id="004",
        ),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, dochod_pozostaly=Decimal("5000"), ryczalty_dotad=Decimal("9500")),
            NA_31_12_2027,
            {"ryczalt": "500"},
            id="005",
        ),
        pytest.param(
            replace(
                ROZDYSPONOWANIE_DOMYSLNE, wyplata=Decimal("10000"), wskazane_w_uchwale_sprzed=Decimal("10000"),
            ),
            NA_31_12_2027,
            {"ryczalt": "0"},
            id="006",
        ),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, wyplata=Decimal("1244.50")),
            NA_31_12_2027,
            {"podstawa": "1245", "ryczalt": "125"},
            id="007",
        ),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, wyplata=Decimal("1244.49")),
            NA_31_12_2027,
            {"podstawa": "1244", "ryczalt": "124"},
            id="008",
        ),
        pytest.param(
            replace(ROZDYSPONOWANIE_DOMYSLNE, ryczalty_dotad=Decimal("10000")),
            NA_31_12_2027,
            {"ryczalt": "0", "z_ryczaltu": "30000"},
            id="009",
        ),
    ],
)
def test_rozdysponowanie_przyklad(
    dane: DaneRozdysponowania, na_dzien: date, oczekiwane: dict[str, str],
) -> None:
    obliczenie = _wynik(WYBOR_ESTONSKI_ROZDYSPONOWANIE, dane, na_dzien)
    for klucz, wartosc in oczekiwane.items():
        assert _wartosc(obliczenie, klucz) == Decimal(wartosc), klucz
