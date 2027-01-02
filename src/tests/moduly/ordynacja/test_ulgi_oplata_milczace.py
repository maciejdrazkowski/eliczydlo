"""Przykłady 2-20 do 2-39 N11-1-2: opłata prolongacyjna i milczące umorzenie, wartości przepisane z przykładów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_ulgi import DaneProlongacyjnej, DaneUmorzenia, RodzajUlgi
from eliczydlo.moduly.ordynacja.reguly_ulgi import MILCZACE_UMORZENIE, OPLATA_PROLONGACYJNA
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from tests.moduly.ordynacja.przepisy_ulgi import PrzepisyUlgi

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisyUlgi()
TERMIN_RATY = date(2026, 4, 24)


def _prolongacyjna(
    *,
    rodzaj: RodzajUlgi = RodzajUlgi.PODATEK,
    termin_pierwotny: date = date(2026, 3, 25),
    podanie: date = date(2026, 3, 25),
    termin_raty: date = TERMIN_RATY,
    decyzja: date = date(2026, 3, 4),
    kleska: bool = False,
    podatek_panstwowy: bool = True,
) -> DaneProlongacyjnej:
    return DaneProlongacyjnej(
        kwota=Decimal(10000),
        rodzaj=rodzaj,
        termin_pierwotny=termin_pierwotny,
        podanie=podanie,
        termin_raty=termin_raty,
        decyzja=decyzja,
        kleska_albo_wypadek_losowy=kleska,
        podatek_panstwowy=podatek_panstwowy,
    )


def _oplata(d: DaneProlongacyjnej) -> Decimal:
    o = policz(OPLATA_PROLONGACYJNA, d, cechy=CECHY, na_dzien=d.decyzja, przepisy=PRZEPISY)
    return o.kwota("oplata").wartosc


# Wiersze 2-20 do 2-25: 10 000 zł, termin raty 24.04.2026, stawka z dnia decyzji połowa.
@pytest.mark.parametrize(
    ("dane", "wynik"),
    [
        (_prolongacyjna(decyzja=date(2026, 3, 4)), Decimal(45)),
        (_prolongacyjna(decyzja=date(2026, 3, 5)), Decimal(43)),
        (_prolongacyjna(decyzja=date(2026, 3, 5), kleska=True), Decimal(0)),
        (_prolongacyjna(rodzaj=RodzajUlgi.ZALEGLOSC, termin_pierwotny=date(2026, 2, 25),
                        podanie=date(2026, 3, 25), decyzja=date(2026, 4, 10)), Decimal(43)),
        (_prolongacyjna(rodzaj=RodzajUlgi.SKLADKA, termin_pierwotny=date(2026, 3, 20),
                        podanie=date(2026, 3, 25), decyzja=date(2026, 4, 10)), Decimal(43)),
    ],
    ids=["2-20", "2-21", "2-22", "2-24", "2-25"],
)
def test_oplata_prolongacyjna_przyklady(dane: DaneProlongacyjnej, wynik: Decimal) -> None:
    assert _oplata(dane) == wynik


def test_oplata_prolongacyjna_2_23_podatek_lokalny_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _oplata(_prolongacyjna(podatek_panstwowy=False))
    assert blad.value.kod == "ordynacja.oplata_lokalna"
    assert blad.value.pole == "podatek_panstwowy"


def test_oplata_prolongacyjna_2_26_termin_raty_przed_poczatkiem_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _oplata(_prolongacyjna(rodzaj=RodzajUlgi.ZALEGLOSC, termin_pierwotny=date(2026, 2, 25),
                               podanie=date(2026, 3, 25), decyzja=date(2026, 4, 10),
                               termin_raty=date(2026, 3, 25)))
    assert blad.value.kod == "ordynacja.termin_raty_za_wczesny"
    assert blad.value.pole == "termin_raty"


def _umorzenie(
    *,
    wniosek: date = date(2027, 1, 4),
    rok_podatkowy_od: date = date(2027, 1, 1),
    kwota_w_roku: Decimal = Decimal(4950),
    wezwanie: bool = False,
    odmowa_zgody: bool = False,
    stan_nadzwyczajny: bool = False,
    dni_zawieszenia: int = 0,
    rozstrzygnieto: date | None = None,
) -> DaneUmorzenia:
    return DaneUmorzenia(
        wniosek=wniosek,
        rok_podatkowy_od=rok_podatkowy_od,
        kwota_w_roku=kwota_w_roku,
        wezwanie=wezwanie,
        odmowa_zgody=odmowa_zgody,
        stan_nadzwyczajny=stan_nadzwyczajny,
        dni_zawieszenia=dni_zawieszenia,
        rozstrzygnieto=rozstrzygnieto,
    )


def _milczaco(d: DaneUmorzenia) -> bool:
    o = policz(MILCZACE_UMORZENIE, d, cechy=CECHY, na_dzien=d.wniosek, przepisy=PRZEPISY)
    wartosc = o.ustalenie("milczaco").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _data(d: DaneUmorzenia, klucz: str) -> date:
    o = policz(MILCZACE_UMORZENIE, d, cechy=CECHY, na_dzien=d.wniosek, przepisy=PRZEPISY)
    wartosc = o.ustalenie(klucz).wartosc
    assert isinstance(wartosc, date)
    return wartosc


def test_milczace_2_30_termin_minal_bez_decyzji() -> None:
    d = _umorzenie()
    assert _milczaco(d)
    assert _data(d, "koniec") == date(2027, 3, 5)
    assert _data(d, "zalatwiono") == date(2027, 3, 6)
    assert _data(d, "ostateczne") == date(2027, 3, 19)


# Wiersz 2-31: kwota równa płacy minimalnej z dnia wniosku jest w limicie, powyżej nie.
@pytest.mark.parametrize(("kwota", "wynik"), [(Decimal("4949.99"), True), (Decimal("4950"), True), (Decimal("4950.01"), False)])
def test_milczace_2_31_limit_kwoty_w_roku(kwota: Decimal, wynik: bool) -> None:
    assert _milczaco(_umorzenie(kwota_w_roku=kwota)) is wynik


# Wiersz 2-32: decyzja w dniu końca terminu wyłącza milczące załatwienie, dzień po końcu nie.
def test_milczace_2_32_decyzja_w_dniu_konca_wylacza() -> None:
    assert not _milczaco(_umorzenie(rozstrzygnieto=date(2027, 3, 5)))


def test_milczace_2_32_decyzja_dzien_po_koncu_nie_wylacza() -> None:
    assert _milczaco(_umorzenie(rozstrzygnieto=date(2027, 3, 6)))


def test_milczace_2_33_rok_przed_nowymi_zasadami_wylacza() -> None:
    assert not _milczaco(_umorzenie(rok_podatkowy_od=date(2026, 7, 1)))


def test_milczace_2_34_wezwanie_wylacza() -> None:
    assert not _milczaco(_umorzenie(wezwanie=True))


def test_milczace_2_34_odmowa_zgody_wylacza() -> None:
    assert not _milczaco(_umorzenie(odmowa_zgody=True))


def test_milczace_2_34_stan_nadzwyczajny_wylacza() -> None:
    assert not _milczaco(_umorzenie(stan_nadzwyczajny=True))


def test_milczace_2_35_zawieszenie_10_dni_przesuwa_koniec() -> None:
    d = _umorzenie(dni_zawieszenia=10)
    assert _data(d, "koniec") == date(2027, 3, 15)
    assert _data(d, "zalatwiono") == date(2027, 3, 16)


# Art. 67a § 13 i art. 12 § 5: 14. dzień po 15.03.2027 to 29.03 (drugi dzień Wielkanocy), skutek przechodzi na 30.03.
def test_milczace_2_35_ostateczne_w_dzien_wolny_przechodzi_na_nastepny_roboczy() -> None:
    d = _umorzenie(dni_zawieszenia=10)
    assert _data(d, "ostateczne_ustawowe") == date(2027, 3, 29)
    assert _data(d, "ostateczne") == date(2027, 3, 30)


def test_milczace_2_36_wniosek_przed_2027_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _milczaco(_umorzenie(wniosek=date(2026, 12, 31), rok_podatkowy_od=date(2027, 1, 1)))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_milczace_2_37_ujemne_dni_zawieszenia_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _milczaco(_umorzenie(dni_zawieszenia=-1))
    assert blad.value.kod == "ordynacja.dni_ujemne"
    assert blad.value.pole == "dni_zawieszenia"


def test_milczace_2_38_zawieszenie_przesuwa_koniec_na_wtorek() -> None:
    d = _umorzenie(wniosek=date(2027, 1, 5), dni_zawieszenia=10)
    assert _data(d, "koniec") == date(2027, 3, 16)
    assert _data(d, "zalatwiono") == date(2027, 3, 17)


def test_milczace_2_39_koniec_w_sobote_przesuwa_sie_na_poniedzialek() -> None:
    d = _umorzenie(dni_zawieszenia=8)
    assert _data(d, "koniec") == date(2027, 3, 15)
    assert _data(d, "zalatwiono") == date(2027, 3, 16)
