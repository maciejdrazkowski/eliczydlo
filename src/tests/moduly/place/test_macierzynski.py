"""Zasiłek macierzyński, podwyższenie i wyrównanie: przykłady 1 do 35 z opisu kroku N06-place-2-5 na regułach.

Wartości oczekiwane są przepisane z przykładów, nie z kodu. Reguła liczy na prawdziwym zbiorze przepisów.
Przykłady 24 do 29, 33 i 34 wymagają bazy i stoją w pliku `test_macierzynski_usluga.py`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_macierzynski import (
    CzescMacierzynskiego,
    DaneMacierzynskiego,
    DaneWyrownania,
    RodzajMacierzynskiego,
    Wniosek30a,
)
from eliczydlo.moduly.place.reguly_macierzynski import (
    WYBOR_WYROWNANIA_MACIERZYNSKIEGO,
    WYBOR_ZASILKU_MACIERZYNSKIEGO,
)
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
MACIERZYNSKI = RodzajMacierzynskiego.MACIERZYNSKI
MAJ = Okres.miesiac(2027, 5)
CZERWIEC = Okres.miesiac(2027, 6)
# Poród i wniosek 1 czerwca 2027 roku, chyba że przykład podaje inaczej.
WNIOSEK_CZERWIEC = Wniosek30a(zlozono=date(2027, 6, 1), porod=date(2027, 6, 1))


def _dane(
    rodzaj: RodzajMacierzynskiego = MACIERZYNSKI,
    okres: Okres = CZERWIEC,
    podstawa: str = "6000",
    wniosek: Wniosek30a | None = None,
    rodzicielski: bool = False,
    wymiar: str = "0",
    bezrobotnej: str | None = None,
    ojciec: bool = False,
) -> DaneMacierzynskiego:
    return DaneMacierzynskiego(
        rodzaj=rodzaj,
        okres=okres,
        podstawa=Decimal(podstawa),
        wniosek=wniosek,
        rodzicielski_w_pierwszym_roku=rodzicielski,
        wymiar_pracy=Decimal(wymiar),
        zasilek_bezrobotnej=None if bezrobotnej is None else Decimal(bezrobotnej),
        ojciec_a_matka_nieubezpieczona=ojciec,
    )


def _zasilek(dane: DaneMacierzynskiego, na_dzien: date | None = None) -> Obliczenie:
    return policz(
        WYBOR_ZASILKU_MACIERZYNSKIEGO, dane, cechy=CECHY, na_dzien=na_dzien or dane.okres.od, przepisy=PRZEPISY,
    )


def _kwoty(o: Obliczenie) -> tuple[Decimal, Decimal]:
    return o.kwota("zasilek_macierzynski").wartosc, o.kwota("podwyzszenie").wartosc


# Przykład 1: macierzyński w całym maju, 200 zł dziennie bez wniosku.
def test_przyklad_1_macierzynski_caly_miesiac() -> None:
    assert _kwoty(_zasilek(_dane(okres=MAJ))) == (Decimal("6200"), Decimal("0"))


# Przykład 2: ten sam miesiąc z wnioskiem 30a daje 81,5 % podstawy.
def test_przyklad_2_macierzynski_z_wnioskiem_30a() -> None:
    wniosek = Wniosek30a(zlozono=date(2027, 5, 10), porod=date(2027, 5, 1))
    assert _kwoty(_zasilek(_dane(okres=MAJ, wniosek=wniosek))) == (Decimal("5053"), Decimal("0"))


# Przykład 3: uzupełniający za 7 dni.
def test_przyklad_3_uzupelniajacy_7_dni() -> None:
    okres = Okres(date(2027, 6, 1), date(2027, 6, 7))
    assert _kwoty(_zasilek(_dane(rodzaj=RodzajMacierzynskiego.UZUPELNIAJACY, okres=okres))) == (Decimal("1400"), Decimal("0"))


# Przykład 4: ojcowski za 14 dni.
def test_przyklad_4_ojcowski_14_dni() -> None:
    okres = Okres(date(2027, 6, 1), date(2027, 6, 14))
    assert _kwoty(_zasilek(_dane(rodzaj=RodzajMacierzynskiego.OJCOWSKI, okres=okres))) == (Decimal("2800"), Decimal("0"))


# Przykład 5: rodzicielski w czerwcu bez wniosku, 70 %.
def test_przyklad_5_rodzicielski_bez_wniosku() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI)
    assert _kwoty(_zasilek(dane)) == (Decimal("4200"), Decimal("0"))


# Przykład 6: rodzicielski z wnioskiem, gdy wykorzystany w pierwszym roku, 81,5 %.
def test_przyklad_6_rodzicielski_z_wnioskiem_w_pierwszym_roku() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, wniosek=WNIOSEK_CZERWIEC, rodzicielski=True)
    assert _kwoty(_zasilek(dane)) == (Decimal("4890"), Decimal("0"))


# Przykład 7: ten sam wniosek, ale bez dnia urlopu w pierwszym roku, wraca 70 %.
def test_przyklad_7_rodzicielski_z_wnioskiem_bez_dnia_w_pierwszym_roku() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, wniosek=WNIOSEK_CZERWIEC, rodzicielski=False)
    assert _kwoty(_zasilek(dane)) == (Decimal("4200"), Decimal("0"))


# Przykład 8: drugi rodzic ma 70 % także z wnioskiem.
def test_przyklad_8_drugi_rodzic_z_wnioskiem() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI_DRUGIEGO_RODZICA, wniosek=WNIOSEK_CZERWIEC)
    assert _kwoty(_zasilek(dane)) == (Decimal("4200"), Decimal("0"))


# Przykład 9: wniosek w dniu terminu i dzień wcześniej są oba przyjęte, termin to 22.06.2027.
@pytest.mark.parametrize("zlozono", [date(2027, 6, 21), date(2027, 6, 22)])
def test_przyklad_9_wniosek_w_terminie(zlozono: date) -> None:
    wniosek = Wniosek30a(zlozono=zlozono, porod=date(2027, 6, 1))
    assert _kwoty(_zasilek(_dane(wniosek=wniosek))) == (Decimal("4890"), Decimal("0"))


# Przykład 10: wniosek po terminie to odmowa z polem wniosku.
def test_przyklad_10_wniosek_po_terminie() -> None:
    wniosek = Wniosek30a(zlozono=date(2027, 6, 23), porod=date(2027, 6, 1))
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(wniosek=wniosek))
    assert blad.value.kod == "place.wniosek_30a_po_terminie"
    assert blad.value.pole == "wniosek.zlozono"


# Przykład 11: wniosek przed porodem to odmowa.
def test_przyklad_11_wniosek_przed_porodem() -> None:
    wniosek = Wniosek30a(zlozono=date(2027, 5, 31), porod=date(2027, 6, 1))
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(wniosek=wniosek))
    assert blad.value.kod == "place.wniosek_30a_przed_porodem"


# Przykład 12: podstawa 999,99 daje 0,01 podwyższenia do 1000 zł.
def test_przyklad_12_podwyzszenie_999_99() -> None:
    assert _kwoty(_zasilek(_dane(podstawa="999.99"))) == (Decimal("999.99"), Decimal("0.01"))


# Przykład 13: podstawa równa 1000 zł nie ma podwyższenia.
def test_przyklad_13_podwyzszenie_rowne_1000() -> None:
    assert _kwoty(_zasilek(_dane(podstawa="1000.00"))) == (Decimal("1000.00"), Decimal("0"))


# Przykład 14: podstawa powyżej 1000 zł nie ma podwyższenia.
def test_przyklad_14_podwyzszenie_powyzej_1000() -> None:
    assert _kwoty(_zasilek(_dane(podstawa="1000.01"))) == (Decimal("1000.01"), Decimal("0"))


# Przykład 15: 10 dni czerwca, podwyższenie 160 zł za miesiąc dzielone przez 30 dni miesiąca 30-dniowego.
def test_przyklad_15_czesc_miesiaca_czerwiec() -> None:
    okres = Okres(date(2027, 6, 1), date(2027, 6, 10))
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, okres=okres, podstawa="1200")
    assert _kwoty(_zasilek(dane)) == (Decimal("280.00"), Decimal("53.33"))


# Przykład 16: 10 dni maja, podwyższenie dzielone przez 31 dni miesiąca kalendarzowego.
def test_przyklad_16_czesc_miesiaca_maj() -> None:
    okres = Okres(date(2027, 5, 1), date(2027, 5, 10))
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, okres=okres, podstawa="1200")
    assert _kwoty(_zasilek(dane)) == (Decimal("280.00"), Decimal("51.61"))


# Przykład 17: zasiłek bezrobotnej 700 zł zmniejsza świadczenie do 300 zł, podwyższenie 90 zł.
def test_przyklad_17_zasilek_bezrobotnej_700() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, podstawa="300", bezrobotnej="700")
    assert _kwoty(_zasilek(dane)) == (Decimal("210.00"), Decimal("90.00"))


# Przykład 18: zasiłek bezrobotnej większy niż 1000 zł zeruje podwyższenie.
def test_przyklad_18_zasilek_bezrobotnej_1200() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, podstawa="300", bezrobotnej="1200")
    assert _kwoty(_zasilek(dane)) == (Decimal("210.00"), Decimal("0"))


# Przykład 19: rodzicielski z wymiarem 0,5 w czerwcu, podstawa 6000 zł.
def test_przyklad_19_rodzicielski_wymiar_pol() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, wymiar="0.5")
    assert _kwoty(_zasilek(dane)) == (Decimal("2100.00"), Decimal("0"))


# Przykład 20: wymiar 0,5 zmniejsza zasiłek i podwyższenie o połowę.
def test_przyklad_20_rodzicielski_wymiar_pol_z_podwyzszeniem() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, podstawa="1200", wymiar="0.5")
    assert _kwoty(_zasilek(dane)) == (Decimal("420.00"), Decimal("80.00"))


# Przykład 21: wymiar równy 1 to błąd wymiaru.
def test_przyklad_21_wymiar_rowny_1() -> None:
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, wymiar="1"))
    assert blad.value.kod == "place.wymiar_pracy_bledny"


# Przykład 22: wymiar w macierzyńskim nie dotyczy zasiłku.
def test_przyklad_22_wymiar_w_macierzynskim() -> None:
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(wymiar="0.5"))
    assert blad.value.kod == "place.wymiar_pracy_nie_dotyczy"


# Przykład 23: ojciec, matka nieubezpieczona, rodzicielski: zasiłek z budżetu państwa.
def test_przyklad_23_ojciec_matka_nieubezpieczona() -> None:
    dane = _dane(rodzaj=RodzajMacierzynskiego.RODZICIELSKI, ojciec=True)
    o = _zasilek(dane)
    assert _kwoty(o) == (Decimal("4200"), Decimal("0"))
    assert o.ustalenie("finansowanie").wartosc == "budżet państwa"


# Reguła dostaje jeden miesiąc, więc okres przez dwa miesiące to odmowa, a nie zgadywanie podziału.
def test_okres_przez_dwa_miesiace_to_odmowa() -> None:
    okres = Okres(date(2027, 6, 20), date(2027, 7, 10))
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(okres=okres))
    assert blad.value.kod == "place.okres_poza_miesiacem"
    assert blad.value.pole == "okres"


# Przykład 30: macierzyński od 5 do 31.08.2026 to 27 dni, a dzień przed początkiem reguły nie ma reguły.
def test_przyklad_30_sierpien_2026() -> None:
    okres = Okres(date(2026, 8, 5), date(2026, 8, 31))
    assert _kwoty(_zasilek(_dane(okres=okres))) == (Decimal("5400"), Decimal("0"))


def test_przyklad_30_dzien_4_sierpnia_brak_reguly() -> None:
    okres = Okres(date(2026, 8, 5), date(2026, 8, 31))
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(okres=okres), na_dzien=date(2026, 8, 4))
    assert blad.value.kod == "przepisy.brak_reguly"


# Przykład 31: 7 dni przy podstawie 4271,355 zaokrąglone do grosza.
def test_przyklad_31_siedem_dni_zaokraglenie() -> None:
    okres = Okres(date(2027, 6, 1), date(2027, 6, 7))
    dane = _dane(okres=okres, podstawa="4271.355")
    assert _kwoty(_zasilek(dane)) == (Decimal("996.65"), Decimal("0"))


# Przykład 32: 10 dni przy tej samej podstawie, połówka grosza w górę.
def test_przyklad_32_dziesiec_dni_polowa_grosza() -> None:
    okres = Okres(date(2027, 6, 1), date(2027, 6, 10))
    dane = _dane(okres=okres, podstawa="4271.355")
    assert _kwoty(_zasilek(dane)) == (Decimal("1423.79"), Decimal("0"))


def _wyrownanie(
    czesci: tuple[CzescMacierzynskiego, ...],
    porod: date = date(2026, 6, 1),
    rodzicielski: bool = False,
    zlozono: date = date(2027, 6, 1),
) -> Obliczenie:
    dane = DaneWyrownania(porod=porod, rodzicielski_w_pierwszym_roku=rodzicielski, czesci=czesci)
    return policz(WYBOR_WYROWNANIA_MACIERZYNSKIEGO, dane, cechy=CECHY, na_dzien=zlozono, przepisy=PRZEPISY)


# 140 dni po 6000 zł: 28 000 zł w 100 %, wypłacono 22 820 zł (81,5 %), czyli 5 180 zł różnicy.
CZESC_140_DNI = CzescMacierzynskiego(
    okres=Okres(date(2026, 6, 1), date(2026, 10, 18)), podstawa=Decimal("6000"), wyplacono=Decimal("22820"),
)


# Przykład 24: wyrównanie to różnica od faktycznie wypłaconych zasiłków.
def test_przyklad_24_wyrownanie_roznica() -> None:
    o = _wyrownanie((CZESC_140_DNI,))
    assert o.kwota("wyrownanie").wartosc == Decimal("5180")


# Przykład 25: wniosek przed końcem pierwszego roku życia to odmowa.
def test_przyklad_25_wyrownanie_przed_rokiem() -> None:
    with pytest.raises(Odmowa) as blad:
        _wyrownanie((CZESC_140_DNI,), zlozono=date(2027, 5, 31))
    assert blad.value.kod == "place.wyrownanie_przed_rokiem"


# Przykład 26: wniosek dzień po końcu pierwszego roku życia jest przyjęty.
def test_przyklad_26_wyrownanie_po_roku() -> None:
    o = _wyrownanie((CZESC_140_DNI,), zlozono=date(2027, 6, 2))
    assert o.kwota("wyrownanie").wartosc == Decimal("5180")


# Przykład 27: rodzicielski w pierwszym roku życia wyklucza wyrównanie.
def test_przyklad_27_rodzicielski_w_pierwszym_roku() -> None:
    with pytest.raises(Odmowa) as blad:
        _wyrownanie((CZESC_140_DNI,), rodzicielski=True)
    assert blad.value.kod == "place.wyrownanie_nie_przysluguje"


# Przykład 35: wypłacono 23 000 zł, więc wyrównanie to 5 000 zł, a nie stały procent podstawy.
def test_przyklad_35_wyrownanie_wedlug_wyplaconego() -> None:
    czesc = CzescMacierzynskiego(
        okres=Okres(date(2026, 6, 1), date(2026, 10, 18)), podstawa=Decimal("6000"), wyplacono=Decimal("23000"),
    )
    assert _wyrownanie((czesc,)).kwota("wyrownanie").wartosc == Decimal("5000")
