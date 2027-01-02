"""Zatory płatnicze ryczałtu: przykłady Z1 do Z53, odmowy, forma firmy i przyjęcie.

Oczekiwane kwoty są z tabeli przykładów, a nie z kodu. Kwota, której przykład nie wymienia, nie jest sprawdzana.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu, kod_czesci
from eliczydlo.moduly.ryczalt.dane_zatory import (
    DaneZatorow,
    PozycjaZatoru,
    RodzajZatoru,
    ResztaZatoru,
    StanZatoru,
    ZaplataZatoru,
)
from eliczydlo.moduly.ryczalt.reguly_zatory import ZATORY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
ROK_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))
ROK_2028 = Okres(date(2028, 1, 1), date(2028, 12, 31))
ROK_2029 = Okres(date(2029, 1, 1), date(2029, 12, 31))
ROK_2030 = Okres(date(2030, 1, 1), date(2030, 12, 31))
GRUDZIEN_2026 = Okres.miesiac(2026, 12)
STYCZEN_2026 = Okres.miesiac(2026, 1)
STYCZEN_2027 = Okres.miesiac(2027, 1)
ZLOZENIE_2026 = date(2027, 4, 30)

# Kody części z opisu: źródło i stawka razy 1000.
D_30 = ("D_30", ZrodloPrzychodu.DZIALALNOSC, "0.03")
D_170 = ("D_170", ZrodloPrzychodu.DZIALALNOSC, "0.17")
N_85 = ("N_85", ZrodloPrzychodu.NAJEM_PRYWATNY, "0.085")


def _czesc(czesc: tuple[str, ZrodloPrzychodu, str], przychod: str) -> CzescRyczaltu:
    kod, zrodlo, stawka = czesc
    assert kod_czesci(zrodlo, Decimal(stawka)) == kod
    return CzescRyczaltu(kod, zrodlo, Decimal(stawka), Decimal(przychod))


BAZA_WIERZYTELNOSC = PozycjaZatoru(
    klucz="s1",
    numer="FV/1/2026",
    rodzaj=RodzajZatoru.WIERZYTELNOSC,
    kwota=Decimal("1000"),
    brutto=Decimal("1000"),
    termin_zaplaty=date(2026, 10, 2),
    data_dokumentu=date(2026, 9, 15),
    zaplaty=(),
    udzial_licznik=Decimal(1),
    udzial_mianownik=Decimal(1),
    korzysta=True,
    zakup_towaru=None,
    dluznik_w_postepowaniu=False,
    dzialalnosc_w_polsce=True,
    powiazani=False,
    w_kosztach_pit=False,
    przychod_kasowy=False,
    dzien_przychodu_kasowego=None,
    stan=None,
)
BAZA_ZOBOWIAZANIE = replace(
    BAZA_WIERZYTELNOSC,
    rodzaj=RodzajZatoru.ZOBOWIAZANIE,
    zakup_towaru=True,
    w_kosztach_pit=None,
    przychod_kasowy=None,
)
# Stan A z opisu: ujęte 1 000, nic nie spłacono, bez reszt, złożenie 30.04.2027.
STAN_A = StanZatoru(ujeto=Decimal("1000"), splacono=Decimal(0), reszty=(), dzien_zlozenia=ZLOZENIE_2026)


def _dane(
    *pozycje: PozycjaZatoru,
    okres: Okres = ROK_2026,
    zlozenie: date = ZLOZENIE_2026,
    koniec: date | None = None,
    czesci: tuple[CzescRyczaltu, ...] = (_czesc(D_170, "5000"),),
    wagi: tuple[Decimal, ...] | None = None,
) -> DaneZatorow:
    return DaneZatorow(
        okres=okres,
        dzien_zlozenia=zlozenie,
        koniec_rozliczen=koniec,
        czesci=czesci,
        wagi=tuple(czesc.przychod for czesc in czesci) if wagi is None else wagi,
        pozycje=pozycje,
    )


def _licz(dane: DaneZatorow, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(ZATORY, dane, cechy=cechy, na_dzien=dane.okres.do, przepisy=PRZEPISY)


def _zaplata(dzien: date, kwota: str) -> ZaplataZatoru:
    return ZaplataZatoru(dzien, Decimal(kwota))


# Przykłady Z1 do Z53: dane wejścia i oczekiwane kwoty wyniku.
PRZYKLADY = [
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, termin_zaplaty=date(2026, 10, 1))),
                 {"po_zatorach.D_170": "4000"}, id="Z1"),
    pytest.param(_dane(BAZA_WIERZYTELNOSC),
                 {"po_zatorach.D_170": "4000", "ujeto.s1": "1000"}, id="Z2"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, termin_zaplaty=date(2026, 10, 3))),
                 {"po_zatorach.D_170": "5000"}, id="Z3"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, zaplaty=(_zaplata(date(2027, 4, 30), "1000"),))),
                 {"po_zatorach.D_170": "5000", "ujeto.s1": "0"}, id="Z4"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, zaplaty=(_zaplata(date(2027, 5, 1), "1000"),))),
                 {"po_zatorach.D_170": "4000"}, id="Z5"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, stan=STAN_A, zaplaty=(_zaplata(date(2027, 8, 1), "1000"),)),
                       okres=ROK_2027),
                 {"zwiekszenie.s1": "1000", "po_zatorach.D_170": "6000"}, id="Z6"),
    pytest.param(_dane(BAZA_ZOBOWIAZANIE), {"po_zatorach.D_170": "6000"}, id="Z7"),
    pytest.param(_dane(replace(BAZA_ZOBOWIAZANIE, zakup_towaru=False)),
                 {"po_zatorach.D_170": "5000"}, id="Z8"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("8000"), brutto=Decimal("8000"))),
                 {"po_zatorach.D_170": "0", "reszta.s1.2026": "3000", "nierozliczone": "3000"}, id="Z9"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("3000"), brutto=Decimal("3000"),
                      stan=StanZatoru(Decimal("3000"), Decimal(0), (ResztaZatoru(2026, Decimal("3000")),),
                                      ZLOZENIE_2026)),
              okres=ROK_2029, zlozenie=date(2030, 4, 30), czesci=(_czesc(D_170, "2000"),)),
        {"po_zatorach.D_170": "0", "reszty_uzyte": "2000", "nierozliczone": "0"}, id="Z10"),
    # Reszta z 2026 roku w miesiącu 2029 r.: koniec odliczenia przypada 31.12.2029, czyli po końcu czerwca, więc zostaje.
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("3000"), brutto=Decimal("3000"),
                      stan=StanZatoru(Decimal("3000"), Decimal(0), (ResztaZatoru(2026, Decimal("3000")),),
                                      ZLOZENIE_2026)),
              okres=Okres.miesiac(2029, 6), zlozenie=date(2030, 4, 30), czesci=(_czesc(D_170, "2000"),)),
        {"po_zatorach.D_170": "0", "reszty_uzyte": "2000", "nierozliczone": "1000"}, id="Z10_miesiac"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("3000"), brutto=Decimal("3000"),
                      stan=StanZatoru(Decimal("3000"), Decimal(0), (ResztaZatoru(2026, Decimal("3000")),),
                                      ZLOZENIE_2026)),
              okres=ROK_2030, zlozenie=date(2031, 4, 30), czesci=(_czesc(D_170, "2000"),)),
        {"po_zatorach.D_170": "2000", "reszty_uzyte": "0", "reszta.s1.2026": "3000", "nierozliczone": "0"},
        id="Z11"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, powiazani=True), okres=GRUDZIEN_2026, zlozenie=date(2027, 1, 20)),
        {"po_zatorach.D_170": "5000"}, id="Z12"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, powiazani=True, termin_zaplaty=date(2026, 10, 3)),
              okres=STYCZEN_2027, zlozenie=date(2027, 2, 22)),
        {"po_zatorach.D_170": "5000"}, id="Z13"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, zaplaty=(_zaplata(date(2026, 11, 10), "400"),))),
                 {"po_zatorach.D_170": "4400", "ujeto.s1": "600"}, id="Z14"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, data_dokumentu=date(2024, 12, 10), termin_zaplaty=date(2026, 9, 30))),
        {"po_zatorach.D_170": "5000"}, id="Z15"),
    pytest.param(
        _dane(replace(BAZA_ZOBOWIAZANIE, data_dokumentu=date(2024, 12, 10), termin_zaplaty=date(2026, 9, 30))),
        {"po_zatorach.D_170": "6000"}, id="Z16"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, udzial_licznik=Decimal(1), udzial_mianownik=Decimal(2))),
        {"po_zatorach.D_170": "4500", "ujeto.s1": "500"}, id="Z17"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, termin_zaplaty=date(2026, 10, 12)), koniec=date(2026, 12, 31)),
        {"po_zatorach.D_170": "4000"}, id="Z18"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, przychod_kasowy=True, dzien_przychodu_kasowego=None)),
        {"po_zatorach.D_170": "5000"}, id="Z20"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("400"), brutto=Decimal("400")),
              czesci=(_czesc(D_30, "3000"), _czesc(D_170, "1000"), _czesc(N_85, "4000")),
              wagi=(Decimal("3000"), Decimal("1000"), Decimal("4000"))),
        {"po_zatorach.D_30": "2700", "po_zatorach.D_170": "900", "po_zatorach.N_85": "4000"}, id="Z21"),
    pytest.param(
        _dane(replace(BAZA_ZOBOWIAZANIE, stan=STAN_A, zaplaty=(_zaplata(date(2027, 8, 1), "1000"),)),
              okres=ROK_2027),
        {"po_zatorach.D_170": "4000"}, id="Z22"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, dluznik_w_postepowaniu=True)),
                 {"po_zatorach.D_170": "5000"}, id="Z23"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, stan=StanZatoru(Decimal("1000"), Decimal(0),
                                                          (ResztaZatoru(2026, Decimal("1000")),), ZLOZENIE_2026),
                      zaplaty=(_zaplata(date(2027, 8, 1), "1000"),)),
              okres=ROK_2027),
        {"zwiekszenie.s1": "0", "reszta.s1.2026": "0"}, id="Z24"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, data_dokumentu=date(2024, 12, 10), termin_zaplaty=date(2026, 9, 30)),
              zlozenie=date(2026, 12, 31)),
        {"po_zatorach.D_170": "4000"}, id="Z25"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, data_dokumentu=date(2024, 12, 10), termin_zaplaty=date(2026, 9, 30)),
              zlozenie=date(2027, 1, 1)),
        {"po_zatorach.D_170": "5000"}, id="Z26"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, dzialalnosc_w_polsce=False)),
                 {"po_zatorach.D_170": "5000"}, id="Z36"),
    pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, w_kosztach_pit=True)),
                 {"po_zatorach.D_170": "5000"}, id="Z37"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, data_dokumentu=date(2025, 10, 1), termin_zaplaty=date(2025, 10, 15)),
              okres=STYCZEN_2026, zlozenie=date(2026, 2, 20)),
        {"po_zatorach.D_170": "4000"}, id="Z38"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, stan=STAN_A, zaplaty=(_zaplata(date(2028, 2, 15), "1000"),)),
              okres=ROK_2027, zlozenie=date(2028, 4, 30)),
        {"zwiekszenie.s1": "0", "po_zatorach.D_170": "5000"}, id="Z39"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, stan=STAN_A, zaplaty=(_zaplata(date(2028, 2, 15), "1000"),)),
              okres=ROK_2028, zlozenie=date(2029, 4, 30)),
        {"zwiekszenie.s1": "1000", "po_zatorach.D_170": "6000"}, id="Z40"),
    pytest.param(
        _dane(replace(BAZA_ZOBOWIAZANIE, stan=STAN_A, zaplaty=(_zaplata(date(2028, 2, 15), "1000"),)),
              okres=ROK_2027, zlozenie=date(2028, 4, 30)),
        {"po_zatorach.D_170": "5000"}, id="Z41"),
    pytest.param(
        _dane(replace(BAZA_ZOBOWIAZANIE, stan=STAN_A, zaplaty=(_zaplata(date(2028, 2, 15), "1000"),)),
              okres=ROK_2028, zlozenie=date(2029, 4, 30)),
        {"po_zatorach.D_170": "4000"}, id="Z42"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, data_dokumentu=date(2026, 3, 10), stan=STAN_A,
                      zaplaty=(_zaplata(date(2029, 10, 15), "1000"),)),
              okres=ROK_2029, zlozenie=date(2030, 4, 30)),
        {"zwiekszenie.s1": "1000", "po_zatorach.D_170": "6000"}, id="Z43"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, dluznik_w_postepowaniu=True, stan=STAN_A,
                      zaplaty=(_zaplata(date(2027, 8, 1), "1000"),)),
              okres=ROK_2027),
        {"zwiekszenie.s1": "1000"}, id="Z44"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("16000"), brutto=Decimal("16000"),
                      udzial_licznik=Decimal(1), udzial_mianownik=Decimal(2),
                      stan=StanZatoru(Decimal("8000"), Decimal(0),
                                      (ResztaZatoru(2026, Decimal("3000")),), ZLOZENIE_2026),
                      zaplaty=(_zaplata(date(2027, 8, 1), "16000"),)),
              okres=ROK_2027),
        {"zwiekszenia": "5000", "reszta.s1.2026": "0"}, id="Z45"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("8000"), brutto=Decimal("8000"),
                      stan=StanZatoru(Decimal("8000"), Decimal(0),
                                      (ResztaZatoru(2026, Decimal("3000")),), ZLOZENIE_2026),
                      zaplaty=(_zaplata(date(2027, 8, 1), "2000"),)),
              okres=ROK_2027, czesci=(_czesc(D_170, "500"),)),
        {"zwiekszenie.s1": "2000", "reszty_uzyte": "2500", "po_zatorach.D_170": "0", "reszta.s1.2026": "500"},
        id="Z46"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, dzien_przychodu_kasowego=date(2026, 6, 15), przychod_kasowy=True,
                      data_dokumentu=date(2022, 6, 1))),
        {"po_zatorach.D_170": "4000"}, id="Z48"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, stan=STAN_A, zaplaty=(_zaplata(date(2027, 3, 1), "1000"),)),
              okres=ROK_2027),
        {"zwiekszenia": "0"}, id="Z49"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, zaplaty=(_zaplata(date(2027, 8, 1), "1000"),)), okres=ROK_2027),
        {"po_zatorach.D_170": "5000", "splaty.s1": "0"}, id="Z50"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("1000"), brutto=Decimal("1230"),
                      zaplaty=(_zaplata(date(2026, 11, 10), "615"),))),
        {"po_zatorach.D_170": "4500", "ujeto.s1": "500"}, id="Z51"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, stan=StanZatoru(Decimal("1000"), Decimal("600"), (), ZLOZENIE_2026),
                      zaplaty=(_zaplata(date(2029, 9, 1), "400"),)),
              okres=ROK_2029, zlozenie=date(2030, 4, 30)),
        {"zwiekszenie.s1": "400"}, id="Z52"),
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, korzysta=False, dluznik_w_postepowaniu=None,
                      dzialalnosc_w_polsce=None, powiazani=None, w_kosztach_pit=None, przychod_kasowy=None)),
        {"po_zatorach.D_170": "5000"}, id="Z53"),
    # R083 W2: wierzytelność odjęta w 2026, zapłata 15.03.2028 po likwidacji na koniec 2027. Zeznanie za 2027 r.
    # złożone 20.04.2028 zawiera zapłatę, więc zwiększenie 10 000 zł i przychód 11 000 zł.
    pytest.param(
        _dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("10000"), brutto=Decimal("10000"),
                      stan=StanZatoru(Decimal("10000"), Decimal(0), (), ZLOZENIE_2026),
                      zaplaty=(_zaplata(date(2028, 3, 15), "10000"),)),
              okres=ROK_2027, zlozenie=date(2028, 4, 20), koniec=date(2027, 12, 31),
              czesci=(_czesc(D_170, "1000"),)),
        {"zwiekszenie.s1": "10000", "po_zatorach.D_170": "11000"}, id="R083_W2"),
    # R083 W1: zobowiązanie z 2027 r. zapłacone 5.05.2027. W czerwcu przychód 3 000 zł zmniejsza się o resztę 3 000 zł,
    # a 4 000 zł zostaje. Rok 2027 jest w stanie raz, więc klucz odliczenia nie powtarza się.
    pytest.param(
        _dane(replace(BAZA_ZOBOWIAZANIE, klucz="z1", kwota=Decimal("10000"), brutto=Decimal("10000"),
                      stan=StanZatoru(Decimal("10000"), Decimal("10000"),
                                      (ResztaZatoru(2027, Decimal("7000")),), ZLOZENIE_2026)),
              okres=Okres.miesiac(2027, 6), zlozenie=date(2027, 7, 20),
              czesci=(_czesc(D_170, "3000"),)),
        {"po_zatorach.D_170": "0", "uzyte.z1.2027": "3000", "reszta.z1.2027": "4000"}, id="R083_W1"),
]


@pytest.mark.parametrize(("dane", "oczekiwane"), PRZYKLADY)
def test_przyklad_daje_oczekiwany_wynik(dane: DaneZatorow, oczekiwane: dict[str, str]) -> None:
    ob = _licz(dane)
    for klucz, wartosc in oczekiwane.items():
        assert ob.kwota(klucz).wartosc == Decimal(wartosc), klucz


@pytest.mark.parametrize(
    ("dane", "kod", "pole"),
    [
        pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, powiazani=None)), "ryczalt.zator_brak_odpowiedzi",
                     "pozycje.0.powiazani", id="Z19"),
        pytest.param(_dane(replace(BAZA_ZOBOWIAZANIE, zakup_towaru=None)), "ryczalt.zator_brak_odpowiedzi",
                     "pozycje.0.zakup_towaru", id="Z27"),
        pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, dluznik_w_postepowaniu=None)),
                     "ryczalt.zator_brak_odpowiedzi", "pozycje.0.dluznik_w_postepowaniu", id="Z28"),
        pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, dzialalnosc_w_polsce=None)),
                     "ryczalt.zator_brak_odpowiedzi", "pozycje.0.dzialalnosc_w_polsce", id="Z29"),
        pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, w_kosztach_pit=None)),
                     "ryczalt.zator_brak_odpowiedzi", "pozycje.0.w_kosztach_pit", id="Z30"),
        pytest.param(_dane(replace(BAZA_WIERZYTELNOSC, przychod_kasowy=None)),
                     "ryczalt.zator_brak_odpowiedzi", "pozycje.0.przychod_kasowy", id="Z31"),
        pytest.param(
            _dane(replace(BAZA_WIERZYTELNOSC, zaplaty=(_zaplata(date(2026, 11, 1), "600"),
                                                      _zaplata(date(2026, 11, 2), "500")))),
            "ryczalt.zator_nadplata", "pozycje.0.zaplaty", id="Z32"),
    ],
)
def test_odmowa_wskazuje_kod_i_pole(dane: DaneZatorow, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert (blad.value.kod, blad.value.pole) == (kod, pole)


def test_zwiekszenie_bez_stawki_daje_odmowe() -> None:
    # Z47: zobowiązanie w roku bez przychodu i bez części, nie ma stawki do zwiększenia.
    dane = _dane(
        replace(BAZA_ZOBOWIAZANIE, kwota=Decimal("10000"), brutto=Decimal("10000")), czesci=(), wagi=()
    )
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.zator_brak_stawki", None)


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_KPIR_SKALA, "ryczalt.inna_forma", id="Z33"),
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="Z34"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="Z35"),
    ],
)
def test_forma_spoza_ryczaltu_daje_wiersz_brak(cechy: Cechy, kod: str) -> None:
    dostepnosc = ZATORY.dostepnosc(cechy, ROK_2026.do)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == kod


def test_jdg_na_ryczalcie_liczy_zatory() -> None:
    assert ZATORY.dostepnosc(JDG_RYCZALT, ROK_2026.do).stan is Stan.LICZY


def test_stan_dla_prawa_w_tym_okresie_to_blad_programu() -> None:
    # Stan mówi o prawie z okresu wcześniejszego, więc prawo w tym okresie z takim stanem jest sprzecznością.
    dane = _dane(replace(BAZA_WIERZYTELNOSC, stan=STAN_A))
    with pytest.raises(ValueError):
        _licz(dane)


def test_zwiekszenia_wierzytelnosci_nie_przekraczaja_odliczen() -> None:
    # Przyjęcie: wierzytelność 8 000 odlicza się w 2026 r. (Z9), a w 2027 r. zapłata 8 000 zdejmuje resztę 3 000 i zwiększa
    # przychód o 5 000. Zwiększenia z obu lat nie przekraczają odliczeń z obu lat.
    ob_2026 = _licz(_dane(replace(BAZA_WIERZYTELNOSC, kwota=Decimal("8000"), brutto=Decimal("8000"))))
    stan = StanZatoru(
        ujeto=ob_2026.kwota("ujeto.s1").wartosc,
        splacono=Decimal(0),
        reszty=(ResztaZatoru(2026, ob_2026.kwota("reszta.s1.2026").wartosc),),
        dzien_zlozenia=ZLOZENIE_2026,
    )
    dane_2027 = _dane(
        replace(
            BAZA_WIERZYTELNOSC, kwota=Decimal("8000"), brutto=Decimal("8000"), stan=stan,
            zaplaty=(_zaplata(date(2027, 8, 1), "8000"),),
        ),
        okres=ROK_2027, zlozenie=date(2028, 4, 30),
    )
    ob_2027 = _licz(dane_2027)

    zwiekszone = ob_2026.kwota("zwiekszenia").wartosc + ob_2027.kwota("zwiekszenia").wartosc
    odliczone = (
        ob_2026.kwota("zmniejszenia_uzyte").wartosc
        + ob_2027.kwota("zmniejszenia_uzyte").wartosc
        + ob_2027.kwota("reszty_uzyte").wartosc
    )
    assert ob_2027.kwota("zwiekszenie.s1").wartosc == Decimal(5000)
    assert zwiekszone <= odliczone


def test_czesciowa_zaplata_najpierw_oddaje_kwote_odliczona() -> None:
    # Stan z opisu 046: ujęte 8 000 zł, z czego 5 000 zł odliczono w 2026 r. Reszta 3 000 zł z 2026 r. w 2030 r. nie jest
    # już ważna. Zapłata 2 000 zł najpierw oddaje kwotę odliczoną, więc zwiększa przychód, a reszta zostaje.
    stan = StanZatoru(Decimal("8000"), Decimal(0), (ResztaZatoru(2026, Decimal("3000")),), ZLOZENIE_2026)
    dane = _dane(
        replace(
            BAZA_WIERZYTELNOSC,
            kwota=Decimal("8000"),
            brutto=Decimal("8000"),
            stan=stan,
            zaplaty=(_zaplata(date(2030, 6, 1), "2000"),),
        ),
        okres=ROK_2030,
        zlozenie=date(2031, 4, 30),
    )
    ob = _licz(dane)
    assert ob.kwota("zwiekszenie.s1").wartosc == Decimal(2000)
    assert ob.kwota("po_zatorach.D_170").wartosc == Decimal(7000)


# Art. 11 ust. 13: termin 31.01.2027 daje 90. dzień 1.05.2027, a koniec rozliczeń to 31.12.2026.
# Prawo cofa się na koniec rozliczeń tylko wtedy, gdy 90. dzień nie jest późniejszy niż złożenie zeznania.
# Zeznanie z 30.04.2027 go nie ujmuje, korekta z 4.05.2027 ujmuje.
@pytest.mark.parametrize(
    ("baza", "klucz", "zlozenie", "oczekiwane"),
    [
        pytest.param(BAZA_WIERZYTELNOSC, "po_zatorach.D_170", date(2027, 4, 30), "5000", id="wierzytelnosc-zeznanie"),
        pytest.param(BAZA_WIERZYTELNOSC, "po_zatorach.D_170", date(2027, 5, 1), "5000", id="wierzytelnosc-90-dzien"),
        pytest.param(BAZA_WIERZYTELNOSC, "po_zatorach.D_170", date(2027, 5, 4), "4000", id="wierzytelnosc-korekta"),
        pytest.param(BAZA_ZOBOWIAZANIE, "zwiekszenie.s1", date(2027, 4, 30), "0", id="zobowiazanie-zeznanie"),
        pytest.param(BAZA_ZOBOWIAZANIE, "zwiekszenie.s1", date(2027, 5, 4), "1000", id="zobowiazanie-korekta"),
    ],
)
def test_koniec_rozliczen_90_dzien_po_zlozeniu(
    baza: PozycjaZatoru, klucz: str, zlozenie: date, oczekiwane: str
) -> None:
    dane = _dane(
        replace(baza, termin_zaplaty=date(2027, 1, 31)), zlozenie=zlozenie, koniec=date(2026, 12, 31),
    )
    assert _licz(dane).kwota(klucz).wartosc == Decimal(oczekiwane)


# Dłużnik, którego pozycja nie wchodzi do zeznania przez art. 11 ust. 13, dostaje uwagę o korekcie w śladzie.
def test_zobowiazanie_po_zlozeniu_ma_uwage_o_korekcie() -> None:
    dane = _dane(replace(BAZA_ZOBOWIAZANIE, termin_zaplaty=date(2027, 1, 31)), koniec=date(2026, 12, 31))
    ob = _licz(dane)
    assert ob.ustalenie("uwaga.s1").opis == "W dniu zeznania nie minęło 90 dni. Gdy miną, popraw to zeznanie."
    assert ob.kwota("zwiekszenie.s1").wartosc == Decimal(0)


D_85 = ("D_85", ZrodloPrzychodu.DZIALALNOSC, "0.085")
# Trzy części, wagi 3000 przed odliczeniami, przychody po nich 1000, 3000 i 1000: granice to przychody po odliczeniach.
CZESCI_TRZY = (_czesc(D_170, "1000"), _czesc(D_85, "3000"), _czesc(D_30, "1000"))
WAGI_TRZY = (Decimal("3000"), Decimal("3000"), Decimal("3000"))


# Zmniejszenie 4000 przy granicach 1000, 3000, 1000: pierwsza i ostatnia część dochodzą do granicy, nadwyżka idzie do środkowej.
# Program dzieli kwotę proporcjonalnie do wag i odbiera nadwyżkę z części na granicy, więc suma części zgadza się z kwotą.
def test_zmniejszenie_ponad_granice_pierwszej_i_ostatniej_czesci_idzie_do_srodkowej() -> None:
    wierzytelnosc = replace(BAZA_WIERZYTELNOSC, kwota=Decimal("4000"), brutto=Decimal("4000"))
    ob = _licz(_dane(wierzytelnosc, czesci=CZESCI_TRZY, wagi=WAGI_TRZY))
    assert ob.kwota("zmniejszenia_uzyte").wartosc == Decimal("4000")
    assert ob.kwota("zmniejszenia_czesci.D_170").wartosc == Decimal("1000")
    assert ob.kwota("zmniejszenia_czesci.D_85").wartosc == Decimal("2000")
    assert ob.kwota("zmniejszenia_czesci.D_30").wartosc == Decimal("1000")
    assert ob.kwota("po_zatorach.D_85").wartosc == Decimal("1000")


# Zmniejszenie równe sumie granic (5000) i o grosz większe: w obu przypadkach każda część zjada swoją granicę, a nic nie przepada.
@pytest.mark.parametrize("kwota", ["5000", "5000.01"])
def test_zmniejszenie_rowne_sumie_granic_i_o_grosz_wieksze_zjada_czesci(kwota: str) -> None:
    wierzytelnosc = replace(BAZA_WIERZYTELNOSC, kwota=Decimal(kwota), brutto=Decimal(kwota))
    ob = _licz(_dane(wierzytelnosc, czesci=CZESCI_TRZY, wagi=WAGI_TRZY))
    assert ob.kwota("zmniejszenia_uzyte").wartosc == Decimal("5000")
    assert ob.kwota("po_zatorach.D_170").wartosc == Decimal(0)
    assert ob.kwota("po_zatorach.D_85").wartosc == Decimal(0)
    assert ob.kwota("po_zatorach.D_30").wartosc == Decimal(0)
