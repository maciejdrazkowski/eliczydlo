"""Dochód z ryczałtu od dochodów spółek: wartości z przykładów N09-4-6 wpisane na stałe, nie wyliczane tą samą funkcją."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import (
    CelWydatku,
    DaneNieujawnionych,
    DanePodzialu,
    DaneSkladnika,
    DaneSwiadczenia,
    DaneWydatku,
    DaneWynagrodzeniaWspolnika,
    DaneZmianyWartosci,
    Swiadczenie,
    Uzycie,
    WartoscSkladnika,
)
from eliczydlo.moduly.cit.reguly_estonski_dochod import (
    WYBOR_NIEUJAWNIONE,
    WYBOR_PODZIAL,
    WYBOR_SKLADNIK,
    WYBOR_UKRYTE_ZYSKI,
    WYBOR_WYDATEK,
    WYBOR_WYNAGRODZENIE,
    WYBOR_ZMIANA,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Wybor

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)

NA_31_12_2027 = date(2027, 12, 31)
NA_31_12_2026 = date(2026, 12, 31)


def _dochod[D](wybor: Wybor[D], dane: D, na_dzien: date, cechy: Cechy = SPOLKA_ESTONSKA) -> Decimal:
    obliczenie = policz(wybor, dane, cechy=cechy, na_dzien=na_dzien, przepisy=wczytaj_przepisy())
    (klucz,) = obliczenie.wyniki
    return obliczenie.kwota(klucz).wartosc


def _podzial(
    do_wyplaty: str, straty: str = "0", zysk: str = "0", w_tym: str = "0", juz: str = "0", zaliczka: bool = False,
) -> DanePodzialu:
    return DanePodzialu(
        zysk_netto=Decimal(zysk),
        w_tym_z_rolnictwa_i_lasow=Decimal(w_tym),
        juz_podzielone=Decimal(juz),
        do_wyplaty=Decimal(do_wyplaty),
        na_straty_sprzed_ryczaltu=Decimal(straty),
        zaliczka=zaliczka,
    )


def _swiadczenie(
    rodzaj: Swiadczenie,
    kwota: str,
    *,
    rok_od: date = date(2027, 1, 1),
    beneficjent: bool = True,
    zwiazek: bool = True,
    z_podzialu: bool = False,
    rynkowa: str | None = None,
    wniesiona: str | None = None,
) -> DaneSwiadczenia:
    return DaneSwiadczenia(
        rok_od=rok_od,
        rodzaj=rodzaj,
        beneficjent_wspolnik_lub_powiazany=beneficjent,
        zwiazane_z_prawem_do_zysku=zwiazek,
        wyplata_z_podzialu_zysku=z_podzialu,
        kwota=Decimal(kwota),
        wartosc_rynkowa=None if rynkowa is None else Decimal(rynkowa),
        kwota_wniesiona=None if wniesiona is None else Decimal(wniesiona),
    )


def _wynagrodzenie(wyplacono: str, srednie: str, rok_od: date = date(2027, 1, 1)) -> DaneWynagrodzeniaWspolnika:
    return DaneWynagrodzeniaWspolnika(
        rok_od=rok_od, wyplacono=Decimal(wyplacono), srednie_u_podatnika=Decimal(srednie),
    )


# Podział zysku, N09-4-6 przykłady 001 do 005.
PODZIAL_PRZYKLADY = [
    pytest.param(_podzial("60000", "39999", zysk="100000"), NA_31_12_2027, Decimal("99999"), id="001"),
    pytest.param(_podzial("60000", "40000", zysk="100000"), NA_31_12_2027, Decimal("100000"), id="002"),
    pytest.param(_podzial("100000", "0", zysk="100000", w_tym="30000"), NA_31_12_2027, Decimal("100000"), id="004"),
    pytest.param(_podzial("40000", zysk="0", zaliczka=True), NA_31_12_2027, Decimal("40000"), id="005"),
]

# Ukryty zysk, N09-4-6 przykłady 001 do 019. Przykład 019 to rok 2026, więc stare brzmienie.
_RODZAJE_PO_3000 = (
    Swiadczenie.UMORZENIE_LUB_WYSTAPIENIE,
    Swiadczenie.PODWYZSZENIE_KAPITALU,
    Swiadczenie.DAROWIZNA,
    Swiadczenie.REPREZENTACJA,
    Swiadczenie.FUNDACJA_LUB_TRUST,
    Swiadczenie.DOPLATA_PRZY_POLACZENIU,
    Swiadczenie.ODSETKI_OD_UDZIALU,
    Swiadczenie.UZUPELNIENIE_UDZIALU,
    Swiadczenie.ZMNIEJSZENIE_UDZIALU,
)

UKRYTY_ZYSK_PRZYKLADY = [
    pytest.param(_swiadczenie(Swiadczenie.POZYCZKA_UDZIELONA, "50000"), NA_31_12_2027, Decimal("50000"), id="001"),
    pytest.param(
        _swiadczenie(Swiadczenie.ODSETKI_I_OPLATY_OD_POZYCZKI, "1200"), NA_31_12_2027, Decimal("1200"), id="002",
    ),
    pytest.param(_swiadczenie(Swiadczenie.INNE, "5000", zwiazek=False), NA_31_12_2027, Decimal("0"), id="003"),
    pytest.param(
        _swiadczenie(Swiadczenie.ZWROT_KAPITALU_POZYCZKI, "50000"), NA_31_12_2027, Decimal("0"), id="004",
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.NADWYZKA_CENY, "10000", rynkowa="14000"), NA_31_12_2027, Decimal("4000"), id="005",
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.NADWYZKA_CENY, "10000", rynkowa="9000"), NA_31_12_2027, Decimal("0"), id="006",
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.ZWROT_DOPLATY, "21000", wniesiona="20000"), NA_31_12_2027, Decimal("1000"), id="007",
    ),
    *(
        pytest.param(_swiadczenie(rodzaj, "3000"), NA_31_12_2027, Decimal("3000"), id=f"{n:03d}")
        for n, rodzaj in enumerate(_RODZAJE_PO_3000, start=8)
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.DAROWIZNA, "3000", beneficjent=False), NA_31_12_2027, Decimal("0"), id="017",
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.INNE, "3000", z_podzialu=True), NA_31_12_2027, Decimal("0"), id="018",
    ),
    pytest.param(
        _swiadczenie(Swiadczenie.POZYCZKA_UDZIELONA, "50000", rok_od=date(2026, 1, 1)),
        NA_31_12_2026,
        Decimal("50000"),
        id="019",
    ),
]

# Wynagrodzenie wspólnika ponad limit, N09-4-6 przykłady 001 do 005.
WYNAGRODZENIE_PRZYKLADY = [
    pytest.param(_wynagrodzenie("39999", "8000"), NA_31_12_2027, Decimal("0"), id="001"),
    pytest.param(_wynagrodzenie("40000", "8000"), NA_31_12_2027, Decimal("0"), id="002"),
    pytest.param(_wynagrodzenie("40001", "8000"), NA_31_12_2027, Decimal("1"), id="003"),
    pytest.param(_wynagrodzenie("50000", "12000"), NA_31_12_2027, Decimal("3068.60"), id="004"),
    pytest.param(
        _wynagrodzenie("50000", "12000", rok_od=date(2026, 1, 1)), NA_31_12_2026, Decimal("5726.95"), id="005",
    ),
]

# Składnik majątku, N09-4-6 przykłady 001 do 003.
SKLADNIK_PRZYKLADY = [
    pytest.param(DaneSkladnika(Decimal("2000"), Uzycie.WYLACZNIE_FIRMOWE), NA_31_12_2027, Decimal("0"), id="001"),
    pytest.param(DaneSkladnika(Decimal("2000"), Uzycie.MIESZANE), NA_31_12_2027, Decimal("1000"), id="002"),
    pytest.param(DaneSkladnika(Decimal("2000.01"), Uzycie.MIESZANE), NA_31_12_2027, Decimal("1000.005"), id="003"),
]

# Wydatek niezwiązany, N09-4-6 przykłady 001 do 004.
WYDATEK_PRZYKLADY = [
    pytest.param(
        DaneWydatku(rok_od=date(2027, 1, 1), kwota=Decimal("1000"), cel=CelWydatku.PRZYCHOD_LUB_ZRODLO),
        NA_31_12_2027,
        Decimal("0"),
        id="001",
    ),
    pytest.param(
        DaneWydatku(rok_od=date(2027, 1, 1), kwota=Decimal("1000"), cel=CelWydatku.INNY),
        NA_31_12_2027,
        Decimal("1000"),
        id="002",
    ),
    pytest.param(
        DaneWydatku(rok_od=date(2027, 1, 1), kwota=Decimal("1000"), cel=CelWydatku.SANKCJA_PUBLICZNA),
        NA_31_12_2027,
        Decimal("1000"),
        id="003",
    ),
    pytest.param(
        DaneWydatku(rok_od=date(2026, 1, 1), kwota=Decimal("1000"), cel=CelWydatku.SANKCJA_PUBLICZNA),
        NA_31_12_2026,
        Decimal("1000"),
        id="004",
    ),
]

# Zmiana wartości składników majątku, N09-4-6 przykłady 001 i 002.
ZMIANA_WARTOSCI_PRZYKLADY = [
    pytest.param(
        DaneZmianyWartosci(
            skladniki=(
                WartoscSkladnika(rynkowa=Decimal("100"), podatkowa=Decimal("60")),
                WartoscSkladnika(rynkowa=Decimal("50"), podatkowa=Decimal("30")),
            ),
        ),
        NA_31_12_2027,
        Decimal("60"),
        id="001",
    ),
    pytest.param(
        DaneZmianyWartosci(skladniki=(WartoscSkladnika(rynkowa=Decimal("100"), podatkowa=Decimal("100")),)),
        NA_31_12_2027,
        Decimal("0"),
        id="002",
    ),
]

# Nieujawnione operacje, N09-4-6 przykład 001.
NIEUJAWNIONE_PRZYKLADY = [
    pytest.param(
        DaneNieujawnionych(
            przychody=Decimal("3000"), koszty=Decimal("1000"), kwoty_z_rozdzialu_3a=Decimal("500"),
        ),
        NA_31_12_2027,
        Decimal("4500"),
        id="001",
    ),
]


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), PODZIAL_PRZYKLADY)
def test_podzial_dochod(dane: DanePodzialu, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_PODZIAL, dane, na_dzien) == oczekiwany


def test_podzial_ponad_zysk_odmawia_przy_wyplacie() -> None:
    # Przykład 003: wypłata 60 000 i straty 40 001 przekraczają zysk 100 000 o jeden grosz.
    with pytest.raises(Odmowa) as blad:
        _dochod(WYBOR_PODZIAL, _podzial("60000", "40001", zysk="100000"), NA_31_12_2027)
    assert blad.value.kod == "cit.estonski_podzial_ponad_zysk"
    assert blad.value.pole == "do_wyplaty"


def test_zaliczka_nie_pokrywa_strat_sprzed_ryczaltu() -> None:
    with pytest.raises(Odmowa) as blad:
        _dochod(WYBOR_PODZIAL, _podzial("40000", "1", zaliczka=True), NA_31_12_2027)
    assert blad.value.kod == "cit.estonski_zaliczka_straty"
    assert blad.value.pole == "na_straty_sprzed_ryczaltu"


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), UKRYTY_ZYSK_PRZYKLADY)
def test_ukryty_zysk_dochod(dane: DaneSwiadczenia, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_UKRYTE_ZYSKI, dane, na_dzien) == oczekiwany


def test_podzial_slad_cytuje_litery_art_28m_ust_1_pkt_1() -> None:
    # Dochód z podziału to suma dwóch części, więc ślad ma ogólny punkt i obie litery.
    obliczenie = policz(
        WYBOR_PODZIAL, _podzial("60000", "39999", zysk="100000"),
        cechy=SPOLKA_ESTONSKA, na_dzien=NA_31_12_2027, przepisy=wczytaj_przepisy(),
    )
    (klucz,) = obliczenie.wyniki
    jednostki = {p.jednostka for p in obliczenie.kwota(klucz).przepisy}
    assert {"art. 28m ust. 1 pkt 1", "art. 28m ust. 1 pkt 1 lit. a", "art. 28m ust. 1 pkt 1 lit. b"} <= jednostki


def test_wylaczony_ukryty_zysk_ma_dochod_zero() -> None:
    # Wyłączenie zwraca kwotę `dochod` równą zero, a nie zero bez nazwy.
    dane = _swiadczenie(Swiadczenie.ZWROT_KAPITALU_POZYCZKI, "50000")
    assert _dochod(WYBOR_UKRYTE_ZYSKI, dane, NA_31_12_2027) == Decimal("0")


def test_nadwyzka_ceny_bez_wartosci_rynkowej_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _dochod(WYBOR_UKRYTE_ZYSKI, _swiadczenie(Swiadczenie.NADWYZKA_CENY, "10000"), NA_31_12_2027)


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), WYNAGRODZENIE_PRZYKLADY)
def test_wynagrodzenie_ponad_limit_dochod(
    dane: DaneWynagrodzeniaWspolnika, na_dzien: date, oczekiwany: Decimal,
) -> None:
    assert _dochod(WYBOR_WYNAGRODZENIE, dane, na_dzien) == oczekiwany


def test_wynagrodzenie_bez_sredniej_w_firmie_odmawia() -> None:
    # Średnia równa zero znaczy brak danych, a nie limit zero.
    with pytest.raises(Odmowa) as blad:
        _dochod(WYBOR_WYNAGRODZENIE, _wynagrodzenie("50000", "0"), NA_31_12_2027)
    assert blad.value.kod == "cit.brak_odpowiedzi"
    assert blad.value.pole == "srednie_u_podatnika"


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), SKLADNIK_PRZYKLADY)
def test_skladnik_majatku_dochod(dane: DaneSkladnika, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_SKLADNIK, dane, na_dzien) == oczekiwany


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), WYDATEK_PRZYKLADY)
def test_wydatek_niezwiazany_dochod(dane: DaneWydatku, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_WYDATEK, dane, na_dzien) == oczekiwany


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), ZMIANA_WARTOSCI_PRZYKLADY)
def test_zmiana_wartosci_dochod(dane: DaneZmianyWartosci, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_ZMIANA, dane, na_dzien) == oczekiwany


def test_zmiana_wartosci_ujemna_roznica_dodaje_uwage_o_dwoch_odczytach() -> None:
    # Składnik 2 ma podatkową 70 ponad rynkową 50: dchód po składniku to 40, a odczyt łączny może dać mniej.
    dane = DaneZmianyWartosci(
        skladniki=(
            WartoscSkladnika(rynkowa=Decimal("100"), podatkowa=Decimal("60")),
            WartoscSkladnika(rynkowa=Decimal("50"), podatkowa=Decimal("70")),
        ),
    )
    obliczenie = policz(
        WYBOR_ZMIANA, dane, cechy=SPOLKA_ESTONSKA, na_dzien=NA_31_12_2027, przepisy=wczytaj_przepisy(),
    )
    assert obliczenie.kwota("dochod").wartosc == Decimal("40")
    assert "uwaga" in {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


def test_zmiana_wartosci_bez_ujemnej_roznicy_nie_ma_uwagi() -> None:
    dane = DaneZmianyWartosci(
        skladniki=(
            WartoscSkladnika(rynkowa=Decimal("100"), podatkowa=Decimal("60")),
            WartoscSkladnika(rynkowa=Decimal("50"), podatkowa=Decimal("30")),
        ),
    )
    obliczenie = policz(
        WYBOR_ZMIANA, dane, cechy=SPOLKA_ESTONSKA, na_dzien=NA_31_12_2027, przepisy=wczytaj_przepisy(),
    )
    assert obliczenie.kwota("dochod").wartosc == Decimal("60")
    assert "uwaga" not in {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


@pytest.mark.parametrize(("dane", "na_dzien", "oczekiwany"), NIEUJAWNIONE_PRZYKLADY)
def test_nieujawnione_dochod(dane: DaneNieujawnionych, na_dzien: date, oczekiwany: Decimal) -> None:
    assert _dochod(WYBOR_NIEUJAWNIONE, dane, na_dzien) == oczekiwany


# Przykłady 090 i 091 z każdej reguły: spoza spółki z o.o. na CIT wybór daje odmowę, a nie zero.
_PRZYKLADY_090_091 = [
    (WYBOR_PODZIAL, _podzial("60000", "39999", zysk="100000")),
    (WYBOR_UKRYTE_ZYSKI, _swiadczenie(Swiadczenie.POZYCZKA_UDZIELONA, "50000")),
    (WYBOR_WYNAGRODZENIE, _wynagrodzenie("39999", "8000")),
    (WYBOR_SKLADNIK, DaneSkladnika(Decimal("2000"), Uzycie.WYLACZNIE_FIRMOWE)),
    (
        WYBOR_WYDATEK,
        DaneWydatku(rok_od=date(2027, 1, 1), kwota=Decimal("1000"), cel=CelWydatku.PRZYCHOD_LUB_ZRODLO),
    ),
    (
        WYBOR_ZMIANA,
        DaneZmianyWartosci(skladniki=(WartoscSkladnika(rynkowa=Decimal("100"), podatkowa=Decimal("60")),)),
    ),
    (
        WYBOR_NIEUJAWNIONE,
        DaneNieujawnionych(przychody=Decimal("3000"), koszty=Decimal("1000"), kwoty_z_rozdzialu_3a=Decimal("500")),
    ),
]


@pytest.mark.parametrize("cechy", [JDG, SPOLKA_CYWILNA], ids=["090", "091"])
@pytest.mark.parametrize(
    ("wybor", "dane"),
    _PRZYKLADY_090_091,
    ids=["podzial", "ukryty_zysk", "wynagrodzenie", "skladnik", "wydatek", "zmiana", "nieujawnione"],
)
def test_poza_spolka_na_cit_odmawia(wybor: Wybor[object], dane: object, cechy: Cechy) -> None:
    with pytest.raises(Odmowa) as blad:
        _dochod(wybor, dane, NA_31_12_2027, cechy=cechy)
    assert blad.value.kod == "cit.nie_podatnik"
