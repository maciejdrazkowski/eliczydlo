"""Świadczenie chorobowe: przykłady 1 do 31 z opisu N06-place-2-4 na prawdziwym zbiorze przepisów, wartości z opisu.

Przykład 26 (brak odpowiedzi o przełom roku) i przykłady 32 do 34 dotyczą usługi i stoją w test_choroba_usluga.py.
Terminy z przykładów 34 i 35 sprawdzają testy na końcu pliku.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_choroba import Chorobowe, DaneChoroby
from eliczydlo.moduly.place.dane_nieobecnosci import PrzyczynaChoroby
from eliczydlo.moduly.place.dane_podstawa_zasilku import TytulZasilku
from eliczydlo.moduly.place.reguly_choroba import WYBOR_SWIADCZENIA_CHOROBOWEGO
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
# Domyślnie pracownik ur. 1.01.1990, ubezpieczony od 2020 r., podstawa 5177,40 zł.
PODSTAWA = Decimal("5177.40")
MARZEC = Okres(date(2027, 3, 1), date(2027, 3, 10))


def _dane(
    okres: Okres = MARZEC,
    przyczyna: PrzyczynaChoroby = PrzyczynaChoroby.CHOROBA,
    tytul: TytulZasilku = TytulZasilku.PRACOWNIK,
    chorobowe: Chorobowe = Chorobowe.OBOWIAZKOWE,
    poczatek: date = date(2020, 1, 1),
    bez_wyczekiwania: bool = False,
    w_roku: int = 0,
    okres_zasilkowy: int = 0,
    bez_prawa: int = 0,
    flaga: bool | None = None,
    stawka: Decimal | None = None,
    podstawa: Decimal = PODSTAWA,
    urodzenie: date = date(1990, 1, 1),
) -> DaneChoroby:
    return DaneChoroby(
        tytul=tytul,
        przyczyna=przyczyna,
        okres=okres,
        data_urodzenia=urodzenie,
        poczatek_ubezpieczenia=poczatek,
        chorobowe=chorobowe,
        bez_wyczekiwania=bez_wyczekiwania,
        dni_wynagrodzenia_w_roku=w_roku,
        zasilek_trwa_z_poprzedniego_roku=flaga,
        dni_okresu_zasilkowego=okres_zasilkowy,
        dni_bez_prawa=bez_prawa,
        podstawa=podstawa,
        stawka_zakladowa=stawka,
    )


def _liczy(dane: DaneChoroby) -> Obliczenie:
    return policz(WYBOR_SWIADCZENIA_CHOROBOWEGO, dane, cechy=CECHY, na_dzien=dane.okres.od, przepisy=PRZEPISY)


def _wynik(dane: DaneChoroby) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    o = _liczy(dane)
    return (
        o.kwota("wynagrodzenie_chorobowe").wartosc,
        o.kwota("zasilek_chorobowy").wartosc,
        o.kwota("dni_wynagrodzenia").wartosc,
        o.kwota("dni_zasilku").wartosc,
    )


def _d(dzien: int, miesiac: int = 3, rok: int = 2027) -> date:
    return date(rok, miesiac, dzien)


# Przykłady 1 do 4: limit 33 dni w roku, część dni wynagrodzenia, reszta zasiłek.
@pytest.mark.parametrize(
    ("dane", "oczekiwane"),
    [
        # 1: 1 do 10.03.2027, wykorzystane 26 dni: 7 wynagrodzenia i 3 zasiłku.
        (_dane(okres=Okres(_d(1), _d(10)), w_roku=26), (Decimal("966.45"), Decimal("414.19"), Decimal(7), Decimal(3))),
        # 2: 2 dni, wykorzystane 31: same wynagrodzenie.
        (_dane(okres=Okres(_d(1), _d(2)), w_roku=31), (Decimal("276.13"), Decimal("0.00"), Decimal(2), Decimal(0))),
        # 3: 2 dni, wykorzystane 32: dzień wynagrodzenia i pierwszy zasiłkowy.
        (_dane(okres=Okres(_d(1), _d(2)), w_roku=32), (Decimal("138.06"), Decimal("138.06"), Decimal(1), Decimal(1))),
        # 4: 2 dni, wykorzystane 33: wyłącznie zasiłek.
        (_dane(okres=Okres(_d(1), _d(2)), w_roku=33), (Decimal("0.00"), Decimal("276.13"), Decimal(0), Decimal(2))),
    ],
)
def test_przyklady_1_do_4_limit_wynagrodzenia(dane: DaneChoroby, oczekiwane: tuple[Decimal, ...]) -> None:
    assert _wynik(dane) == oczekiwane


# Przykład 5: ur. 15.06.1976, w 2026 limit wciąż 33 dni (rok urodzenia plus 50 to 2026).
def test_przyklad_5_limit_33_w_roku_ukonczenia_50_lat() -> None:
    dane = _dane(okres=Okres(_d(30, 12, 2026), _d(31, 12, 2026)), w_roku=14, urodzenie=date(1976, 6, 15))
    assert _wynik(dane) == (Decimal("276.13"), Decimal("0.00"), Decimal(2), Decimal(0))


# Przykład 6: ur. 15.06.1976, od 2027 r. limit 14 dni po 50 roku życia; wykorzystane 13: jeden dzień zostaje.
def test_przyklad_6_limit_14_od_2027_roku() -> None:
    dane = _dane(okres=Okres(_d(14, 2, 2027), _d(15, 2, 2027)), w_roku=13, urodzenie=date(1976, 6, 15))
    assert _wynik(dane) == (Decimal("138.06"), Decimal("138.06"), Decimal(1), Decimal(1))


# Przykłady 7 do 10: ciąża, dawca, wypadek w drodze i wypadek przy pracy.
@pytest.mark.parametrize(
    ("dane", "oczekiwane"),
    [
        # 7: ciąża, 3 dni, limit wykorzystany: tylko zasiłek 100 %, okres 270 dni.
        (
            _dane(okres=Okres(_d(1), _d(3)), przyczyna=PrzyczynaChoroby.CIAZA, w_roku=33),
            (Decimal("0.00"), Decimal("517.74"), Decimal(0), Decimal(3)),
        ),
        # 8: dawca, 3 dni, bez wykorzystanych dni: wynagrodzenie 100 %.
        (
            _dane(okres=Okres(_d(1), _d(3)), przyczyna=PrzyczynaChoroby.DAWCA),
            (Decimal("517.74"), Decimal("0.00"), Decimal(3), Decimal(0)),
        ),
        # 9: wypadek w drodze, bez wyczekiwania, 3 dni wynagrodzenia.
        (
            _dane(okres=Okres(_d(1), _d(3)), przyczyna=PrzyczynaChoroby.WYPADEK_W_DRODZE),
            (Decimal("517.74"), Decimal("0.00"), Decimal(3), Decimal(0)),
        ),
        # 10: wypadek przy pracy, 10 dni: bez wynagrodzenia, zasiłek wypadkowy 100 %.
        (
            _dane(okres=Okres(_d(1), _d(10)), przyczyna=PrzyczynaChoroby.WYPADEK_PRZY_PRACY),
            (Decimal("0.00"), Decimal("1725.80"), Decimal(0), Decimal(10)),
        ),
    ],
)
def test_przyklady_7_do_10_przyczyny(dane: DaneChoroby, oczekiwane: tuple[Decimal, ...]) -> None:
    assert _wynik(dane) == oczekiwane


# Przykład 11: maj, 31 dni zasiłku: dzielenie przez 30 daje więcej niż jeden miesiąc.
def test_przyklad_11_zasilek_za_31_dni() -> None:
    dane = _dane(okres=Okres(_d(1, 5), _d(31, 5)), w_roku=33)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("4279.98"), Decimal(0), Decimal(31))


# Przykład 12: ciąża, 10 dni, podstawa 4271,355 zaokrąglona w górę: 1423,79.
def test_przyklad_12_zaokraglenie_w_gore() -> None:
    dane = _dane(okres=Okres(_d(1), _d(10)), przyczyna=PrzyczynaChoroby.CIAZA, w_roku=33, podstawa=Decimal("4271.355"))
    assert _wynik(dane) == (Decimal("0.00"), Decimal("1423.79"), Decimal(0), Decimal(10))


# Przykład 13: ubezpieczony od 1.03.2027, choroba tylko 30.03: cały dzień to wyczekiwanie, prawo od 31.03.
def test_przyklad_13_wyczekiwanie_cala_niezdolnosc() -> None:
    dane = _dane(okres=Okres(_d(30), _d(30)), poczatek=_d(1))
    assert _wynik(dane) == (Decimal("0.00"), Decimal("0.00"), Decimal(0), Decimal(0))


# Przykład 14: jak 13, choroba 30 do 31.03: jeden dzień z prawem.
def test_przyklad_14_jeden_dzien_z_prawem_po_wyczekiwaniu() -> None:
    dane = _dane(okres=Okres(_d(30), _d(31)), poczatek=_d(1))
    assert _wynik(dane) == (Decimal("138.06"), Decimal("0.00"), Decimal(1), Decimal(0))


# Przykład 15: zleceniobiorca dobrowolnie od 1.03.2027: wyczekiwanie 90 dni, prawo od 30.05.
def test_przyklad_15_zleceniobiorca_dobrowolnie_90_dni() -> None:
    dane = _dane(
        okres=Okres(_d(29, 5), _d(31, 5)), tytul=TytulZasilku.NIEPRACOWNIK, chorobowe=Chorobowe.DOBROWOLNE, poczatek=_d(1),
    )
    assert _wynik(dane) == (Decimal("0.00"), Decimal("276.13"), Decimal(0), Decimal(2))


# Przykład 16: jak 13, ale bez wyczekiwania: dzień 30.03 już z prawem.
def test_przyklad_16_bez_wyczekiwania() -> None:
    dane = _dane(okres=Okres(_d(30), _d(30)), poczatek=_d(1), bez_wyczekiwania=True)
    assert _wynik(dane) == (Decimal("138.06"), Decimal("0.00"), Decimal(1), Decimal(0))


# Przykład 17 i 18: okres zasiłkowy 182 dni, dni wyczerpują go dokładnie albo o jeden za dużo.
@pytest.mark.parametrize(
    ("okres_zasilkowy", "oczekiwane"),
    [
        (180, (Decimal("0.00"), Decimal("276.13"), Decimal(0), Decimal(2))),
        (181, (Decimal("0.00"), Decimal("138.06"), Decimal(0), Decimal(1))),
    ],
)
def test_przyklady_17_i_18_okres_zasilkowy_182(okres_zasilkowy: int, oczekiwane: tuple[Decimal, ...]) -> None:
    dane = _dane(okres=Okres(_d(1), _d(2)), w_roku=33, okres_zasilkowy=okres_zasilkowy)
    assert _wynik(dane) == oczekiwane


# Przykład 19: gruźlica, okres 270 dni, 269 już wykorzystane: jeden dzień zasiłku.
def test_przyklad_19_gruzlica_okres_270() -> None:
    dane = _dane(okres=Okres(_d(1), _d(2)), przyczyna=PrzyczynaChoroby.GRUZLICA, w_roku=33, okres_zasilkowy=269)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("138.06"), Decimal(0), Decimal(1))


# Przykład 20: 10 dni, 5 dni bez prawa (art. 16): zasiłek za 5 dni.
def test_przyklad_20_dni_bez_prawa() -> None:
    dane = _dane(okres=Okres(_d(1), _d(10)), w_roku=33, bez_prawa=5)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("690.32"), Decimal(0), Decimal(5))


# Przykład 21: stawka zakładowa 100 % wynagrodzenia, 3 dni.
def test_przyklad_21_stawka_zakladowa_pelna() -> None:
    dane = _dane(okres=Okres(_d(1), _d(3)), stawka=Decimal("1"))
    assert _wynik(dane) == (Decimal("517.74"), Decimal("0.00"), Decimal(3), Decimal(0))


# Przykład 22: stawka zakładowa 0,79 jest niższa niż ustawowa 0,80: odmowa.
def test_przyklad_22_stawka_zakladowa_za_niska() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(_dane(okres=Okres(_d(1), _d(3)), stawka=Decimal("0.79")))
    assert blad.value.kod == "place.stawka_zakladowa_za_niska"


# Przykład 23: stawka zakładowa równa ustawowej 0,80: bez zmiany wyniku.
def test_przyklad_23_stawka_zakladowa_rowna_ustawowej() -> None:
    dane = _dane(okres=Okres(_d(1), _d(3)), stawka=Decimal("0.80"))
    assert _wynik(dane) == (Decimal("414.19"), Decimal("0.00"), Decimal(3), Decimal(0))


# Zlecenie bez dobrowolnego chorobowego: zasiłku nie ma, więc reguła odmawia z kodem, a nie liczy zero.
def test_zlecenie_bez_chorobowego_odmowa() -> None:
    dane = _dane(okres=Okres(_d(1), _d(3)), tytul=TytulZasilku.NIEPRACOWNIK, chorobowe=Chorobowe.BRAK, poczatek=_d(1, 1))
    with pytest.raises(Odmowa) as blad:
        _liczy(dane)
    assert blad.value.kod == "place.chorobowe_bez_skladki"


# Przykłady 24 i 25: zasiłek z poprzedniego roku odbiera dni wynagrodzenia, a jego brak je zostawia.
def test_przyklad_24_zasilek_trwa_z_poprzedniego_roku() -> None:
    dane = _dane(okres=Okres(_d(1, 1, 2027), _d(10, 1, 2027)), flaga=True)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("1380.64"), Decimal(0), Decimal(10))


def test_przyklad_25_zasilek_nie_trwa_z_poprzedniego_roku() -> None:
    dane = _dane(okres=Okres(_d(1, 1, 2027), _d(10, 1, 2027)), flaga=False)
    assert _wynik(dane) == (Decimal("1380.64"), Decimal("0.00"), Decimal(10), Decimal(0))


# Przykład 27: ujemne dni bez prawa to odmowa z nazwą pola.
def test_przyklad_27_dni_ujemne_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(_dane(bez_prawa=-1))
    assert blad.value.kod == "place.dni_ujemne"
    assert blad.value.pole == "dni_bez_prawa"


# Przykład 28: okres 30.03 do 2.04 wprost do reguły: odmowa, bo reguła liczy jeden miesiąc.
def test_przyklad_28_okres_przez_dwa_miesiace_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(_dane(okres=Okres(_d(30), _d(2, 4))))
    assert blad.value.kod == "place.okres_poza_miesiacem"


# Przykład 29: 27.08.2026 to pierwszy dzień przepisu; dzień wcześniej nie ma reguły.
def test_przyklad_29_pierwszy_dzien_przepisu() -> None:
    dane = _dane(okres=Okres(date(2026, 8, 27), date(2026, 8, 27)))
    assert _wynik(dane) == (Decimal("138.06"), Decimal("0.00"), Decimal(1), Decimal(0))


def test_przyklad_29_dzien_przed_przepisem_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(_dane(okres=Okres(date(2026, 8, 26), date(2026, 8, 26))))
    assert blad.value.kod == "przepisy.brak_reguly"


# Przykład 30: okres zasiłkowy 175 i 5 dni bez prawa: zasiłek tylko za dwa dni, reszta ponad okres.
def test_przyklad_30_dni_bez_prawa_zuzywaja_okres() -> None:
    dane = _dane(okres=Okres(_d(1), _d(10)), w_roku=33, okres_zasilkowy=175, bez_prawa=5)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("276.13"), Decimal(0), Decimal(2))


# Przykład 31: wyczekiwanie nie zużywa okresu zasiłkowego: jeden dzień zasiłku przy okresie 181.
def test_przyklad_31_wyczekiwanie_nie_zuzywa_okresu() -> None:
    dane = _dane(okres=Okres(_d(29), _d(31)), poczatek=_d(1), w_roku=33, okres_zasilkowy=181)
    assert _wynik(dane) == (Decimal("0.00"), Decimal("138.06"), Decimal(0), Decimal(1))


# Przykład 34: ostatni dzień zasiłku po ustaniu umowy 30.06.2026 to 29.09.2026 (91 dni).
def test_przyklad_34_zasilek_po_ustaniu_91_dni() -> None:
    assert PRZEPISY.termin("place.zasilek_po_ustaniu", date(2026, 6, 30)).dzien == date(2026, 9, 29)


# Przykład 35: przedawnienie 6 miesięcy od końca choroby 15.07.2026 to 15.01.2027.
def test_przyklad_35_wniosek_o_zasilek_6_miesiecy() -> None:
    assert PRZEPISY.termin("place.wniosek_o_zasilek", date(2026, 7, 15)).dzien == date(2027, 1, 15)
