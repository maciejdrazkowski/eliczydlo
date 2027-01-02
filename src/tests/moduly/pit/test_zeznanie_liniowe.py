"""Zeznanie liniowe: przykłady 4-01 do 4-29b, wiersze formy i odmowy reguły PIT-36L."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_kwoty_zeznania import DaneZwrotow
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import KwotaUlgi
from eliczydlo.moduly.pit.dane_ulgi_firmy import RodzajUlgi
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny
from eliczydlo.moduly.pit.dane_zeznanie_liniowe import DaneZeznaniaLiniowego, RozliczenieDlugow
from eliczydlo.moduly.pit.reguly_zeznanie_liniowe import ZEZNANIE_LINIOWY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

DZIEN = date(2026, 12, 31)
ZERO = Decimal(0)

# Wspólnik spółki cywilnej na liniowym, zgodnie z przykładami (forma F6).
WSPOLNIK_LINIOWY = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY
)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY)
JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
SPOLKA_U_WSPOLNIKOW = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
CIT = Cechy(forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY)
CIT_ESTONSKI = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT_ESTONSKI, vat=StatusVat.CZYNNY
)

PUSTE = DaneZeznaniaLiniowego(
    dochod_zrodla=ZERO,
    strata_zrodla=ZERO,
    ip_wylaczony=ZERO,
    doliczenie_po_zwolnieniu=ZERO,
    strata_z_lat=ZERO,
    spoleczne=ZERO,
    zdrowotna=ZERO,
    ikze=ZERO,
    darowizna=ZERO,
    ulga_br=ZERO,
    ulgi_firmowe=(),
    doliczenia_ulg=ZERO,
    zwroty=DaneZwrotow(od_dochodu=ZERO, od_podatku=ZERO),
    ip_doliczenie_dochodu=ZERO,
    ip_podatek_do_odliczenia=ZERO,
    dlugi=None,
    kraje=(),
    ulga_abolicyjna=ZERO,
    podatek_ip=ZERO,
    br_do_oddania=ZERO,
    br_zwrot=ZERO,
    zaliczki_nalezne=ZERO,
    zaliczki_wplacone=ZERO,
    podatek_po_utracie=ZERO,
    utrata_z_wlasnym_terminem=ZERO,
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _licz(przepisy: Przepisy, **zmiany: object) -> Obliczenie:
    return policz(ZEZNANIE_LINIOWY, replace(PUSTE, **zmiany), cechy=WSPOLNIK_LINIOWY, na_dzien=DZIEN, przepisy=przepisy)


def _dlugi(zwiekszenie: str, zmniejszenie_roku: str, zmniejszenie_z_lat: str, strata_po: str) -> RozliczenieDlugow:
    return RozliczenieDlugow(
        zwiekszenie=Decimal(zwiekszenie),
        zmniejszenie_roku=Decimal(zmniejszenie_roku),
        zmniejszenie_z_lat=Decimal(zmniejszenie_z_lat),
        strata_po=Decimal(strata_po),
    )


# Przykład 4-01 i jego odmiany zaliczkowe: rachunek 200 000 - 20 000 - 19 000 - 14 100 - 10 000 = 136 900.
ZMIANY_4_01: dict[str, object] = {
    "dochod_zrodla": Decimal("200000"),
    "strata_z_lat": Decimal("20000"),
    "spoleczne": Decimal("19000"),
    "zdrowotna": Decimal("14100"),
    "ikze": Decimal("10000"),
}

PRZYKLADY = [
    pytest.param(
        {**ZMIANY_4_01, "zaliczki_wplacone": Decimal("25000")},
        {"podstawa": "136900", "podatek_nalezny": "26011", "do_zaplaty": "1011", "nadplata": "0"},
        id="4-01",
    ),
    pytest.param(
        {**ZMIANY_4_01, "zaliczki_wplacone": Decimal("26011")},
        {"podatek_nalezny": "26011", "do_zaplaty": "0", "nadplata": "0"},
        id="4-02",
    ),
    pytest.param(
        {**ZMIANY_4_01, "zaliczki_wplacone": Decimal("26012")},
        {"podatek_nalezny": "26011", "do_zaplaty": "0", "nadplata": "1"},
        id="4-03",
    ),
    pytest.param(
        {"strata_zrodla": Decimal("30000"), "zaliczki_wplacone": Decimal("100")},
        {"strata": "30000", "podatek_nalezny": "0", "do_zaplaty": "0", "nadplata": "100"},
        id="4-04",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000.49")},
        {"podstawa": "100000", "podatek_nalezny": "19000", "do_zaplaty": "19000", "nadplata": "0"},
        id="4-05",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000.50")},
        {"podstawa": "100001", "podatek_obliczony": "19000.19", "podatek_nalezny": "19000"},
        id="4-06",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100002")},
        {"podstawa": "100002", "podatek_obliczony": "19000.38", "podatek_nalezny": "19000"},
        id="4-07",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100003")},
        {"podstawa": "100003", "podatek_obliczony": "19000.57", "podatek_nalezny": "19001"},
        id="4-08",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("10000"), "spoleczne": Decimal("9000"), "zdrowotna": Decimal("14100")},
        {"odl_spoleczne": "9000", "odl_zdrowotna": "1000", "podstawa": "0", "podatek_nalezny": "0"},
        id="4-09",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("50000"), "dlugi": _dlugi("10000", "15000", "0", "0")},
        {"podstawa_po_dlugach": "45000", "podatek_nalezny": "8550", "do_zaplaty": "8550"},
        id="4-10",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "zwroty": DaneZwrotow(od_dochodu=ZERO, od_podatku=Decimal("500")),
            "kraje": (PodatekZagraniczny(kraj="DE", dochod=Decimal("40000"), podatek=Decimal("1000")),),
        },
        {
            "odliczenie_zagraniczne": "1000",
            "podatek": "18500",
            "podatek_nalezny": "18500",
            "do_zaplaty": "18500",
        },
        id="4-11",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "zwroty": DaneZwrotow(od_dochodu=Decimal("1000"), od_podatku=ZERO)},
        {"podstawa": "101000", "podatek_nalezny": "19190", "do_zaplaty": "19190"},
        id="4-12",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "ulga_abolicyjna": Decimal("1360")},
        {"podatek_po_ulgach": "17640", "podatek_nalezny": "17640", "do_zaplaty": "17640"},
        id="4-13",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "ulga_br": Decimal("30000"),
            "podatek_ip": Decimal("2500"),
            "br_do_oddania": Decimal("100"),
        },
        {"podatek_nalezny": "13300", "zobowiazanie": "15900", "do_zaplaty": "15900", "nadplata": "0"},
        id="4-14",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "darowizna": Decimal("7000")},
        {"odl_darowizna": "6000", "podatek_nalezny": "17860", "do_zaplaty": "17860"},
        id="4-15",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "ip_doliczenie_dochodu": Decimal("10000"),
            "ip_podatek_do_odliczenia": Decimal("500"),
        },
        {"podstawa": "110000", "podatek_po_ulgach": "20400", "podatek_nalezny": "20400", "do_zaplaty": "20400"},
        id="4-16",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("10000"), "strata_z_lat": Decimal("10000")},
        {"po_stracie": "0", "podatek_nalezny": "0", "do_zaplaty": "0"},
        id="4-17",
    ),
    pytest.param(
        {"strata_zrodla": Decimal("30000"), "br_zwrot": Decimal("3000")},
        {"podatek_nalezny": "0", "do_zaplaty": "0", "nadplata": "0", "br_zwrot": "3000"},
        id="4-19",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "ulgi_firmowe": (KwotaUlgi(rodzaj=RodzajUlgi.TERMOMODERNIZACJA, odliczenie=Decimal("53000")),),
        },
        {"odl_ulgi": "53000", "podstawa": "47000", "podatek_nalezny": "8930", "do_zaplaty": "8930"},
        id="4-20",
    ),
    pytest.param(
        # Zwolnienie 85 528 z przychodu 100 000 liczy się przed tą regułą, więc tu wchodzi dochód 14 472.
        {"dochod_zrodla": Decimal("14472")},
        {"podatek_obliczony": "2749.68", "podatek_nalezny": "2750", "do_zaplaty": "2750"},
        id="4-21",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "doliczenie_po_zwolnieniu": Decimal("20000")},
        {"podstawa": "120000", "podatek_nalezny": "22800", "do_zaplaty": "22800"},
        id="4-22",
    ),
    pytest.param(
        {"strata_zrodla": Decimal("30000"), "doliczenie_po_zwolnieniu": Decimal("20000")},
        {"dochod_dzialalnosci": "0", "strata": "10000", "podatek_nalezny": "0", "strata_do_odliczenia": "10000"},
        id="4-22b",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "dlugi": _dlugi("0", "10000", "5000", "0")},
        {
            "podstawa_przed_dlugami": "100000",
            "podstawa_po_dlugach_roku": "90000",
            "podstawa_po_dlugach": "85000",
            "podatek_nalezny": "16150",
        },
        id="4-23",
    ),
    pytest.param(
        {"strata_zrodla": Decimal("30000"), "dlugi": _dlugi("0", "0", "0", "20000")},
        {"strata_do_odliczenia": "20000", "podatek_nalezny": "0", "do_zaplaty": "0"},
        id="4-24",
    ),
    pytest.param(
        {"strata_zrodla": Decimal("10000"), "dlugi": _dlugi("2000", "0", "0", "0")},
        {"strata_do_odliczenia": "0", "podatek_nalezny": "380", "do_zaplaty": "380"},
        id="4-25",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "doliczenia_ulg": Decimal("4000")},
        {"podstawa": "104000", "podatek_nalezny": "19760", "do_zaplaty": "19760"},
        id="4-26",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "ip_wylaczony": Decimal("40000"), "podatek_ip": Decimal("2000")},
        {"podatek_nalezny": "11400", "zobowiazanie": "13400", "do_zaplaty": "13400"},
        id="4-27",
    ),
    pytest.param(
        {"dochod_zrodla": Decimal("100000"), "ip_wylaczony": Decimal("-3000")},
        {"podstawa": "103000", "podatek_nalezny": "19570", "do_zaplaty": "19570"},
        id="4-27b",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("10000"),
            "ulgi_firmowe": (KwotaUlgi(rodzaj=RodzajUlgi.TERMOMODERNIZACJA, odliczenie=Decimal("10000")),),
        },
        {"podatek_nalezny": "0", "do_zaplaty": "0"},
        id="4-28",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "zaliczki_wplacone": Decimal("15000"),
            "podatek_po_utracie": Decimal("12345.67"),
        },
        {
            "podatek_nalezny": "19000",
            "podatek_po_utracie": "12346",
            "zobowiazanie": "31346",
            "do_zaplaty": "16346",
            "nadplata": "0",
        },
        id="4-29",
    ),
    pytest.param(
        {
            "dochod_zrodla": Decimal("100000"),
            "zaliczki_wplacone": Decimal("15000"),
            "podatek_po_utracie": Decimal("12345.67"),
            "utrata_z_wlasnym_terminem": Decimal("12345.67"),
        },
        {"do_zaplaty": "16346", "saldo_zeznania": "4000"},
        id="4-29b",
    ),
]


@pytest.mark.parametrize(("zmiany", "oczekiwane"), PRZYKLADY)
def test_przyklad_zeznania_liniowego(przepisy: Przepisy, zmiany: dict[str, object], oczekiwane: dict[str, str]) -> None:
    wynik = _licz(przepisy, **zmiany)
    for klucz, wartosc in oczekiwane.items():
        assert wynik.kwota(klucz).wartosc == Decimal(wartosc), klucz


def test_dlugi_brak_daje_trzy_rowne_podstawy(przepisy: Przepisy) -> None:
    # Przy braku rozliczenia długów zwiększenie i zmniejszenia nie zmieniają podstawy, więc wszystkie trzy są równe.
    wynik = _licz(przepisy, dochod_zrodla=Decimal("200000"), strata_z_lat=Decimal("20000"), spoleczne=Decimal("19000"),
                  zdrowotna=Decimal("14100"), ikze=Decimal("10000"))
    for klucz in ("podstawa_przed_dlugami", "podstawa_po_dlugach_roku", "podstawa_po_dlugach"):
        assert wynik.kwota(klucz).wartosc == Decimal("136900"), klucz
    assert wynik.kwota("po_stracie").wartosc == Decimal("180000")
    assert wynik.kwota("strata_do_odliczenia").wartosc == Decimal("0")


def test_odliczenie_straty_bez_dochodu_zwraca_strate_do_odliczenia(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, strata_zrodla=Decimal("30000"))
    assert wynik.kwota("strata").wartosc == Decimal("30000")
    assert wynik.kwota("strata_do_odliczenia").wartosc == Decimal("30000")


def test_ulgi_odliczaja_sie_pojedynczo_w_wyniku(przepisy: Przepisy) -> None:
    wynik = _licz(
        przepisy,
        dochod_zrodla=Decimal("100000"),
        ulgi_firmowe=(KwotaUlgi(rodzaj=RodzajUlgi.TERMOMODERNIZACJA, odliczenie=Decimal("53000")),),
    )
    assert wynik.kwota("odl_ulgi/termomodernizacja").wartosc == Decimal("53000")
    assert wynik.kwota("dochod_po_odliczeniach").wartosc == Decimal("47000")


@pytest.mark.parametrize(
    ("zmiany", "pole"),
    [
        pytest.param({"strata_z_lat": Decimal("-1")}, "strata_z_lat", id="4-18"),
        pytest.param({"spoleczne": Decimal("-1")}, "spoleczne", id="ujemne-spoleczne"),
        pytest.param({"dlugi": _dlugi("-1", "0", "0", "0")}, "dlugi.zwiekszenie", id="ujemne-dlugi"),
    ],
)
def test_ujemna_kwota_odmawia_z_polem(przepisy: Przepisy, zmiany: dict[str, object], pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, dochod_zrodla=Decimal("100000"), **zmiany)
    assert blad.value.kod == "pit.zeznanie_kwota_ujemna"
    assert blad.value.pole == pole


def test_ip_wylaczony_moze_byc_ujemny(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, dochod_zrodla=Decimal("100000"), ip_wylaczony=Decimal("-3000"))
    assert wynik.kwota("dochod_dzialalnosci").wartosc == Decimal("103000")


def test_strata_z_lat_ponad_dochod_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, dochod_zrodla=Decimal("10000"), strata_z_lat=Decimal("10000.01"))
    assert blad.value.kod == "pit.strata_ponad_dochod"
    assert blad.value.pole == "strata_z_lat"


def test_ulgi_ponad_dochod_odmawiaja(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            przepisy,
            dochod_zrodla=Decimal("10000"),
            ulgi_firmowe=(KwotaUlgi(rodzaj=RodzajUlgi.TERMOMODERNIZACJA, odliczenie=Decimal("10000.01")),),
        )
    assert blad.value.kod == "pit.odliczenie_ponad_dochod"
    assert blad.value.pole == "ulgi_firmowe"


@pytest.mark.parametrize(
    ("cechy", "stan", "kod"),
    [
        pytest.param(JDG_LINIOWY, Stan.LICZY, None, id="F1-jdg-liniowy"),
        pytest.param(WSPOLNIK_LINIOWY, Stan.LICZY, None, id="F6-wspolnik-liniowy"),
        pytest.param(JDG_SKALA, Stan.NIE_DOTYCZY, "pit.zeznanie_inna_forma", id="F2-skala"),
        pytest.param(JDG_RYCZALT, Stan.NIE_DOTYCZY, "pit.przy_ryczalcie", id="F3-ryczalt"),
        pytest.param(SPOLKA_U_WSPOLNIKOW, Stan.NIE_DOTYCZY, "pit.licz_dla_wspolnika", id="F4-spolka"),
        pytest.param(CIT, Stan.NIE_DOTYCZY, "pit.podatnik_nie_osoba", id="F5-cit"),
        pytest.param(CIT_ESTONSKI, Stan.NIE_DOTYCZY, "pit.podatnik_nie_osoba", id="F5b-cit-estonski"),
    ],
)
def test_wiersze_formy(cechy: Cechy, stan: Stan, kod: str | None) -> None:
    dostepnosc = ZEZNANIE_LINIOWY.dostepnosc(cechy, DZIEN)
    assert dostepnosc.stan is stan
    if kod is None:
        assert dostepnosc.odmowa is None
    else:
        assert dostepnosc.odmowa is not None
        assert dostepnosc.odmowa.kod == kod


def test_rok_przed_2026_nie_ma_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        ZEZNANIE_LINIOWY.dostepnosc(WSPOLNIK_LINIOWY, date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"
