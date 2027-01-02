"""Reguła IP Box: wiersze I1-I17a z przykładów N02-3-8, wartości z tabeli przykładów, a nie z funkcji."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ipbox import CzescPrawa, IpBox, PrawoRoku, ResztaIp
from eliczydlo.moduly.pit.reguly_ipbox import IP_BOX
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
DZIEN = date(2026, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _czesc(przychod: str, koszt: str = "0", licznik: int = 1, mianownik: int = 1) -> CzescPrawa:
    return CzescPrawa(
        przychod=Decimal(przychod), koszt=Decimal(koszt), udzial_licznik=licznik, udzial_mianownik=mianownik
    )


def _prawo(
    prawo_id: int = 1,
    *,
    czesci: tuple[CzescPrawa, ...] | None = None,
    a: str = "0",
    b: str = "0",
    c: str = "0",
    d: str = "0",
    br_biezace: str = "0",
    straty: tuple[ResztaIp, ...] = (),
    br_reszty: tuple[ResztaIp, ...] = (),
    mozna_ustalic: bool = True,
    utracone: bool = False,
) -> PrawoRoku:
    return PrawoRoku(
        id=prawo_id,
        mozna_ustalic=mozna_ustalic,
        utracone=utracone,
        czesci=(_czesc("100000", "40000"),) if czesci is None else czesci,
        nexus_a=Decimal(a),
        nexus_b=Decimal(b),
        nexus_c=Decimal(c),
        nexus_d=Decimal(d),
        br_biezace=Decimal(br_biezace),
        straty=straty,
        br_reszty=br_reszty,
    )


def _policz(
    przepisy: Przepisy, prawa: tuple[PrawoRoku, ...], *, dzien: date = DZIEN, cechy: Cechy = JDG_SKALA
) -> Obliczenie:
    return policz(IP_BOX, IpBox(prawa=prawa), cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _sprawdz(wynik: Obliczenie, podstawa: str, podatek: str, wylaczony: str, poza: str) -> None:
    assert wynik.kwota("podstawa").wartosc == Decimal(podstawa)
    assert wynik.kwota("podatek").wartosc == Decimal(podatek)
    assert wynik.kwota("dochod_wylaczony").wartosc == Decimal(wylaczony)
    assert wynik.kwota("dochod_poza_5").wartosc == Decimal(poza)


# I1: (a + b) × 1,3 / (a + b + c + d) = 13 000 / 20 000 = 0,65; 60 000 × 0,65 = 39 000 zł; poza 21 000 zł.
def test_i1_wskaznik_65_procent_dochodu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="10000", d="10000"),))
    _sprawdz(wynik, "39000", "1950", "39000", "21000")


# I2: 13 / 13 = 1, więc cały dochód 60 000 zł; I2a: 13 / 12,9 przekracza 1, przyjmuje się 1.
@pytest.mark.parametrize("c", ["3", "2.9"], ids=["I2", "I2a"])
def test_i2_i2a_wskaznik_najwyzej_1(przepisy: Przepisy, c: str) -> None:
    wynik = _policz(przepisy, (_prawo(a="10", c=c),))
    _sprawdz(wynik, "60000", "3000", "60000", "0")


# I2b: 13 / 13,1 = 0,992366...; 59 541,9847 zł zaokrąglone do 59 542 zł; podatek 2 977 zł; poza 458,02 zł.
def test_i2b_wskaznik_ulamkowy(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="10", c="3.1"),))
    _sprawdz(wynik, "59542", "2977", "59541.98", "458.02")


# I3: strata 2020 (1 000) ważna do 31.12.2025 wygasła; strata 2021 (2 000) ważna do 31.12.2026. 60 000 - 2 000 - 5 000 = 53 000.
def test_i3_strata_wygasla_i_wazna_w_ostatnim_dniu(przepisy: Przepisy) -> None:
    straty = (ResztaIp(1, 2020, Decimal("1000")), ResztaIp(2, 2021, Decimal("2000")))
    wynik = _policz(przepisy, (_prawo(a="1", straty=straty, br_biezace="5000"),))
    _sprawdz(wynik, "53000", "2650", "60000", "0")
    assert wynik.kwota("strata_uzyto.1").wartosc == Decimal("0")
    assert wynik.kwota("strata_uzyto.2").wartosc == Decimal("2000")


# I3a: strata 2022 (2 000) ważna do 31.12.2027, więc ta sama podstawa 53 000 zł.
def test_i3a_strata_z_2022_wazna_do_2027(przepisy: Przepisy) -> None:
    straty = (ResztaIp(2, 2022, Decimal("2000")),)
    wynik = _policz(przepisy, (_prawo(a="1", straty=straty, br_biezace="5000"),))
    _sprawdz(wynik, "53000", "2650", "60000", "0")


# I4: przychód 1 000 i koszt 4 000 dają stratę 3 000; ta strata zostaje w wyniku roku, a podstawa to zero.
def test_i4_strata_roku_w_wyniku(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(czesci=(_czesc("1000", "4000"),)),))
    _sprawdz(wynik, "0", "0", "-3000", "0")
    assert wynik.kwota("strata_razem").wartosc == Decimal("3000")


# I5: same zera kosztów przy dodatnim dochodzie to odmowa z polem pierwszego kosztu.
def test_i5_zero_kosztow_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, (_prawo(),))
    assert blad.value.kod == "pit.ip_box_bez_kosztow"
    assert blad.value.pole == "prawa.0.nexus_a"


# I6: dochodu nie da się ustalić, T:3259 (art. 30cb ust. 3). Wszystko zero, a prawo zostaje w skali albo na 19 %.
def test_i6_dochodu_nie_da_sie_ustalic(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", mozna_ustalic=False),))
    _sprawdz(wynik, "0", "0", "0", "0")
    assert wynik.ustalenie("poza.1").wartosc is True


# I7: prawo utracone w roku, T:3249 (art. 30ca ust. 13). Wszystko zero, a prawo zostaje poza stawką 5 %.
def test_i7_prawo_utracone_poza_stawka(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", utracone=True),))
    _sprawdz(wynik, "0", "0", "0", "0")
    assert wynik.ustalenie("poza.1").wartosc is True


# I8 do I8c: zaokrąglenie podstawy do złotych od 50 gr i podatku od 50 gr; połowa idzie w górę.
@pytest.mark.parametrize(
    ("przychod", "podstawa", "podatek", "wylaczony"),
    [("100.49", "100", "5", "100.49"), ("100.50", "101", "5", "100.50"), ("130", "130", "7", "130"), ("129", "129", "6", "129")],
    ids=["I8", "I8a", "I8b", "I8c"],
)
def test_i8_zaokraglenie_podstawy_i_podatku(
    przepisy: Przepisy, przychod: str, podstawa: str, podatek: str, wylaczony: str
) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", czesci=(_czesc(przychod),)),))
    _sprawdz(wynik, podstawa, podatek, wylaczony, "0")


# I9: wspólnik 1/2 z dochodem 60 000 zł liczy 30 000 zł po udziale.
def test_i9_udzial_wspolnika_1_2(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", czesci=(_czesc("100000", "40000", 1, 2),)),))
    _sprawdz(wynik, "30000", "1500", "30000", "0")


# I10: ten sam rachunek co I1 na 31.12.2025; reguła obowiązuje od 2019 r., więc wynik się nie zmienia.
def test_i10_rok_2025_jak_i1(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="10000", d="10000"),), dzien=date(2025, 12, 31))
    _sprawdz(wynik, "39000", "1950", "39000", "21000")


# I11: dwa prawa, I1 i I4. Wyniki 60 000 - 3 000 minus poza 21 000 daje dochód wyłączony 36 000 zł.
def test_i11_dwa_prawa_wylaczony_po_stratach(przepisy: Przepisy) -> None:
    prawa = (_prawo(1, a="10000", d="10000"), _prawo(2, czesci=(_czesc("1000", "4000"),)))
    wynik = _policz(przepisy, prawa)
    _sprawdz(wynik, "39000", "1950", "36000", "21000")


# I12: B+R 70 000 zł przy dochodzie 60 000 zł: najwyżej cały dochód; nieodliczone 10 000 zł.
def test_i12_br_najwyzej_do_dochodu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", br_biezace="70000"),))
    _sprawdz(wynik, "0", "0", "60000", "0")
    assert wynik.kwota("br_nieodliczone.1").wartosc == Decimal("10000")


# I13: reszta B+R 2020 (1 000) ważna do 31.12.2026, bieżące 2 000. 60 000 - 3 000 = 57 000 zł.
def test_i13_reszta_br_wazna(przepisy: Przepisy) -> None:
    reszty = (ResztaIp(3, 2020, Decimal("1000")),)
    wynik = _policz(przepisy, (_prawo(a="1", br_biezace="2000", br_reszty=reszty),))
    _sprawdz(wynik, "57000", "2850", "60000", "0")


# I13a: reszta B+R 2019 wygasła 31.12.2025, więc zostaje tylko bieżące B+R: 60 000 - 2 000 = 58 000 zł.
def test_i13a_reszta_br_wygasla(przepisy: Przepisy) -> None:
    reszty = (ResztaIp(3, 2019, Decimal("1000")),)
    wynik = _policz(przepisy, (_prawo(a="1", br_biezace="2000", br_reszty=reszty),))
    _sprawdz(wynik, "58000", "2900", "60000", "0")


# I14: ryczałt, spółka cywilna i spółka z o.o. dostają odmowę braku zamiast liczenia.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY), "pit.ip_box_ryczalt"),
        (
            Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY),
            "pit.ip_box_u_wspolnika",
        ),
        (Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY), "pit.ip_box_spolka"),
    ],
    ids=["ryczalt", "spolka_cywilna", "spolka_zoo"],
)
def test_i14_brak_dla_formy_bez_ip_box(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, (_prawo(a="1"),), cechy=cechy)
    assert blad.value.kod == kod


# I15: ten sam wiersz ip_rok 2025 ma stratę 1 000 i B+R 2 000: 60 000 - 1 000 - 2 000 = 57 000 zł.
def test_i15_strata_i_br_z_jednego_wiersza(przepisy: Przepisy) -> None:
    prawo = _prawo(
        a="1",
        straty=(ResztaIp(1, 2025, Decimal("1000")),),
        br_reszty=(ResztaIp(1, 2025, Decimal("2000")),),
    )
    _sprawdz(_policz(przepisy, (prawo,)), "57000", "2850", "60000", "0")


# I16: część z udziałem 1/2 daje 30 000 zł, część z udziałem 1/4 daje 5 000 zł; razem 35 000 zł.
def test_i16_dwie_czesci_z_roznymi_udzialami(przepisy: Przepisy) -> None:
    czesci = (_czesc("100000", "40000", 1, 2), _czesc("20000", "0", 1, 4))
    _sprawdz(_policz(przepisy, (_prawo(a="1", czesci=czesci),)), "35000", "1750", "35000", "0")


# I17: wspólnik 1/3 ma netto 333,333...; B+R użyte 333,33 zł; zostaje 0,0033 zł, w wyniku tylko grosze.
def test_i17_wspolnik_1_3_tylko_grosze(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", czesci=(_czesc("1000", "0", 1, 3),), br_biezace="1000"),))
    _sprawdz(wynik, "0", "0", "333.33", "0")
    for klucz in ("podstawa", "podatek", "dochod_wylaczony", "dochod_poza_5", "przychod_razem", "koszt_razem"):
        wartosc = wynik.kwota(klucz).wartosc
        assert wartosc == wartosc.quantize(Decimal("0.01"))


# I17a: wspólnik 2/3 ma netto 666,666...; B+R użyte 666,67 zł; reszta wynosi zero, a nie mniej.
def test_i17a_wspolnik_2_3_reszta_nie_mniej_niz_zero(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1", czesci=(_czesc("1000", "0", 2, 3),), br_biezace="1000"),))
    _sprawdz(wynik, "0", "0", "666.67", "0")
    assert wynik.kwota("do_wskaznika.1").wartosc == Decimal("0")


# Przykład z opisu: przychód 100 000, koszt 40 000 bez strat i B+R daje 100 000, 40 000, 60 000, 0, 0.
def test_przyklad_opisu_sumy_bez_strat_i_br(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, (_prawo(a="1"),))
    assert wynik.kwota("przychod_razem").wartosc == Decimal("100000")
    assert wynik.kwota("koszt_razem").wartosc == Decimal("40000")
    assert wynik.kwota("dochod_razem").wartosc == Decimal("60000")
    assert wynik.kwota("br_razem").wartosc == Decimal("0")
    assert wynik.kwota("strata_razem").wartosc == Decimal("0")
