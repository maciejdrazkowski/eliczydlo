"""Przykłady oprocentowania nadpłaty: każdy wiersz z przykładów ma test z wartością z przykładu.

Oczekiwane wartości są przepisane z tabeli przykładów, nie wyliczone kodem. Wiersz 4-24 daje 294 zł według
tabeli stawek, bo do 4.03.2026 obowiązuje 11 %, a przykład podaje 293 zł. Test zostaje przy wartości z przykładu.

Dwa fakty nie mają jeszcze aktu bazowego w akty.toml: koszty upomnienia i termin zwrotu podatku. Test podaje ich
wartości, dopóki akt nie zostanie dopisany. Reszta przepisów idzie z prawdziwych danych.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_oprocentowanie import DaneOprocentowania, ZrodloNadplaty
from eliczydlo.moduly.ordynacja.reguly_oprocentowanie import OPROCENTOWANIE
from eliczydlo.moduly.ordynacja.usluga_oprocentowanie import dzien_liczenia
from eliczydlo.przepisy.terminy import JednostkaOdstepu, Odstep, Przesuniecie, policz, przesun
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_KOSZTY_UPOMNIENIA = "rdzen.koszty_upomnienia"
_ZWROT_PODATKU = "ordynacja.zwrot_podatku"
_KOSZTY_WARTOSC = Wartosc(
    _KOSZTY_UPOMNIENIA,
    "Koszty upomnienia",
    Decimal(16),
    Jednostka.ZL,
    Okno(date(2021, 10, 13), None),
    (Podstawa("DU/2021/67", "§ 1"),),
)


class PrzepisyOprocentowania:
    """Prawdziwe dane z przepisy/dane, z dwoma wyjątkami opisanymi w nagłówku modułu."""

    def __init__(self) -> None:
        self._zbior = wczytaj()

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz == _KOSZTY_UPOMNIENIA:
            return _KOSZTY_WARTOSC
        return self._zbior.wartosc(klucz, dzien)

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        return self._zbior.wartosci(klucz, okres)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return self._zbior.tabela(klucz, dzien)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz != _ZWROT_PODATKU:
            return self._zbior.termin(klucz, zdarzenie, wersja_na)
        # 30 dni od deklaracji z przesunięciem na następny dzień roboczy (art. 76b § 1a pkt 2).
        ustawowy = policz(Odstep(JednostkaOdstepu.DNI, 30, False), zdarzenie)
        dzien = przesun(ustawowy, Przesuniecie.NASTEPNY_ROBOCZY)
        return Termin(klucz, "Zwrot podatku w 30 dni od deklaracji", None, ustawowy, dzien, ())

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        return self._zbior.obowiazuje(klucz, dzien)

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        return self._zbior.brzmienie(podstawa, dzien)


CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisyOprocentowania()


def _dane(
    zrodlo: ZrodloNadplaty,
    powstanie: date,
    *,
    kwota: str = "10000",
    wniosek: date | None = None,
    podatek_dochodowy: bool = False,
    zeznanie: date | None = None,
    elektronicznie: bool = False,
    decyzja: date | None = None,
    uchylenie: date | None = None,
    poczatek: date | None = None,
    publikacja: date | None = None,
    zwrot: date | None = None,
    opoznil: bool = False,
    organ: bool = False,
) -> DaneOprocentowania:
    return DaneOprocentowania(
        zrodlo=zrodlo,
        kwota=Decimal(kwota),
        powstanie=powstanie,
        wniosek=wniosek,
        podatek_dochodowy=podatek_dochodowy,
        zeznanie=zeznanie,
        zeznanie_elektroniczne_pit=elektronicznie,
        decyzja=decyzja,
        uchylenie=uchylenie,
        poczatek_terminu=poczatek,
        publikacja_orzeczenia=publikacja,
        zwrot=zwrot,
        opoznil_podatnik=opoznil,
        przyczynil_sie_organ=organ,
    )


def _policz(d: DaneOprocentowania) -> Obliczenie:
    return policz_regule(OPROCENTOWANIE, d, cechy=CECHY, na_dzien=dzien_liczenia(d), przepisy=PRZEPISY)


def _sprawdz(o: Obliczenie, termin: date | None, oprocentowanie: int | None) -> None:
    if termin is not None:
        assert o.ustalenie("termin_zwrotu").wartosc == termin
    if oprocentowanie is None:
        assert not any(kwota.klucz == "oprocentowanie" for kwota in o.kwoty)
    else:
        assert o.kwota("oprocentowanie").wartosc == Decimal(oprocentowanie)


Z = ZrodloNadplaty

# Wiersze 4-01 do 4-27: źródło, daty i oczekiwany termin zwrotu oraz oprocentowanie z przykładu.
PRZYKLADY: tuple[tuple[str, DaneOprocentowania, date | None, int | None], ...] = (
    (
        "4-01",
        _dane(Z.ZEZNANIE, date(2026, 3, 31), zeznanie=date(2026, 3, 31), zwrot=date(2026, 6, 30)),
        date(2026, 6, 30),
        0,
    ),
    (
        "4-02",
        _dane(Z.ZEZNANIE, date(2026, 3, 31), zeznanie=date(2026, 3, 31), zwrot=date(2026, 7, 1)),
        date(2026, 6, 30),
        268,
    ),
    (
        "4-03 zwrot 18.05",
        _dane(
            Z.ZEZNANIE_ELEKTRONICZNE_PIT, date(2026, 4, 1), zeznanie=date(2026, 4, 1), zwrot=date(2026, 5, 18),
        ),
        date(2026, 5, 18),
        0,
    ),
    (
        "4-03 zwrot 19.05",
        _dane(
            Z.ZEZNANIE_ELEKTRONICZNE_PIT, date(2026, 4, 1), zeznanie=date(2026, 4, 1), zwrot=date(2026, 5, 19),
        ),
        date(2026, 5, 18),
        141,
    ),
    (
        "4-04 kwota 32,00",
        _dane(Z.ZEZNANIE, date(2026, 3, 31), kwota="32.00", zeznanie=date(2026, 3, 31), zwrot=date(2026, 7, 1)),
        date(2026, 6, 30),
        0,
    ),
    (
        "4-04 kwota 32,01",
        _dane(Z.ZEZNANIE, date(2026, 3, 31), kwota="32.01", zeznanie=date(2026, 3, 31), zwrot=date(2026, 7, 1)),
        date(2026, 6, 30),
        1,
    ),
    (
        "4-05",
        _dane(Z.STWIERDZENIE, date(2026, 4, 1), wniosek=date(2026, 4, 1), decyzja=date(2026, 6, 1),
              zwrot=date(2026, 7, 1)),
        date(2026, 7, 1),
        0,
    ),
    (
        "4-06",
        _dane(Z.STWIERDZENIE, date(2026, 4, 1), wniosek=date(2026, 4, 1), decyzja=date(2026, 6, 1),
              zwrot=date(2026, 7, 2)),
        date(2026, 7, 1),
        268,
    ),
    (
        "4-07",
        _dane(Z.STWIERDZENIE, date(2026, 4, 1), wniosek=date(2026, 4, 1), decyzja=date(2026, 6, 2),
              zwrot=date(2026, 6, 10)),
        date(2026, 7, 2),
        204,
    ),
    (
        "4-08",
        _dane(Z.STWIERDZENIE, date(2026, 4, 1), wniosek=date(2026, 4, 1), decyzja=date(2026, 6, 2),
              zwrot=date(2026, 6, 10), opoznil=True),
        date(2026, 7, 2),
        0,
    ),
    (
        "4-09",
        _dane(Z.UCHYLENIE_DECYZJI, date(2026, 4, 1), poczatek=date(2026, 6, 1), uchylenie=date(2026, 6, 1),
              organ=True, zwrot=date(2026, 6, 10)),
        date(2026, 7, 1),
        204,
    ),
    (
        "4-10",
        _dane(Z.UCHYLENIE_DECYZJI, date(2026, 4, 1), poczatek=date(2026, 6, 1), uchylenie=date(2026, 6, 1),
              zwrot=date(2026, 6, 10)),
        date(2026, 7, 1),
        0,
    ),
    (
        "4-11 zwrot 2.11",
        _dane(Z.ZWROT_PODATKU, date(2026, 10, 1), wniosek=date(2026, 10, 1), zwrot=date(2026, 11, 2)),
        date(2026, 11, 2),
        0,
    ),
    (
        "4-11 zwrot 3.11",
        _dane(Z.ZWROT_PODATKU, date(2026, 10, 1), wniosek=date(2026, 10, 1), zwrot=date(2026, 11, 3)),
        date(2026, 11, 2),
        98,
    ),
    (
        "4-12",
        _dane(Z.ORZECZENIE_TK_TSUE, date(2026, 10, 1), wniosek=date(2026, 10, 5), publikacja=date(2026, 10, 2),
              zwrot=date(2026, 10, 10)),
        date(2026, 11, 4),
        29,
    ),
    (
        "4-13",
        _dane(Z.INTERPRETACJA, date(2026, 10, 1), wniosek=date(2026, 10, 5), zwrot=date(2026, 10, 10)),
        None,
        29,
    ),
    (
        "4-17 zwrot brak",
        _dane(Z.ZEZNANIE, date(2026, 3, 31), zeznanie=date(2026, 3, 31)),
        date(2026, 6, 30),
        None,
    ),
    (
        "4-18",
        _dane(Z.KOREKTA_BEZ_DECYZJI, date(2026, 4, 1), wniosek=date(2026, 4, 1), podatek_dochodowy=True,
              zeznanie=date(2026, 3, 31), zwrot=date(2026, 6, 30)),
        date(2026, 6, 30),
        0,
    ),
    (
        "4-19",
        _dane(Z.ZEZNANIE, date(2025, 3, 31), zeznanie=date(2025, 3, 31), zwrot=date(2025, 6, 30)),
        date(2025, 6, 30),
        0,
    ),
    (
        "4-20",
        _dane(Z.UCHYLENIE_DECYZJI, date(2026, 4, 1), uchylenie=date(2026, 6, 1), poczatek=date(2026, 8, 3),
              zwrot=date(2026, 8, 20)),
        date(2026, 9, 2),
        0,
    ),
    (
        "4-21",
        _dane(Z.UCHYLENIE_DECYZJI, date(2026, 4, 1), uchylenie=date(2026, 6, 1), poczatek=date(2026, 8, 3),
              zwrot=date(2026, 9, 3)),
        date(2026, 9, 2),
        273,
    ),
    (
        "4-22",
        _dane(Z.ORZECZENIE_TK_TSUE, date(2026, 10, 1), wniosek=date(2026, 10, 5), publikacja=date(2026, 10, 20)),
        date(2026, 11, 19),
        None,
    ),
    (
        "4-23",
        _dane(Z.INTERPRETACJA, date(2026, 10, 1), decyzja=date(2026, 12, 1)),
        date(2026, 12, 31),
        None,
    ),
    (
        "4-24 zwrot 10.06",
        _dane(Z.KOREKTA_W_TERMINIE, date(2026, 3, 2), wniosek=date(2026, 3, 10), zeznanie=date(2026, 3, 2),
              zwrot=date(2026, 6, 10)),
        date(2026, 6, 10),
        0,
    ),
    (
        "4-24 zwrot 11.06",
        _dane(Z.KOREKTA_W_TERMINIE, date(2026, 3, 2), wniosek=date(2026, 3, 10), zeznanie=date(2026, 3, 2),
              zwrot=date(2026, 6, 11)),
        date(2026, 6, 10),
        293,
    ),
    (
        "4-25 zwrot 24.04",
        _dane(Z.KOREKTA_W_TERMINIE, date(2026, 3, 2), wniosek=date(2026, 3, 10), zeznanie=date(2026, 3, 2),
              elektronicznie=True, zwrot=date(2026, 4, 24)),
        date(2026, 4, 24),
        0,
    ),
    (
        "4-25 zwrot 27.04",
        _dane(Z.KOREKTA_W_TERMINIE, date(2026, 3, 2), wniosek=date(2026, 3, 10), zeznanie=date(2026, 3, 2),
              elektronicznie=True, zwrot=date(2026, 4, 27)),
        date(2026, 4, 24),
        164,
    ),
    (
        "4-26",
        _dane(Z.KOREKTA_BEZ_DECYZJI, date(2026, 4, 1), wniosek=date(2026, 4, 1)),
        date(2026, 6, 1),
        None,
    ),
)


@pytest.mark.parametrize(("nr", "dane", "termin", "oprocentowanie"), PRZYKLADY, ids=[p[0] for p in PRZYKLADY])
def test_przyklad_oprocentowania_nadplaty(
    nr: str, dane: DaneOprocentowania, termin: date | None, oprocentowanie: int | None,
) -> None:
    _sprawdz(_policz(dane), termin, oprocentowanie)


def test_przyklad_4_27_podatek_dochodowy_bez_zeznania_odmawia_z_polem() -> None:
    dane = _dane(Z.KOREKTA_BEZ_DECYZJI, date(2026, 4, 1), wniosek=date(2026, 4, 1), podatek_dochodowy=True)
    with pytest.raises(Odmowa) as blad:
        _policz(dane)
    assert blad.value.kod == "ordynacja.brak_daty_nadplaty"
    assert blad.value.pole == "zeznanie"
    assert ("DU/1997/926", "art. 77 § 1 pkt 6") in {(p.eli, p.jednostka) for p in blad.value.przepisy}


def test_zeznanie_pokazuje_zdarzenie_i_podstawy_odsetek() -> None:
    # Art. 77 § 1 pkt 5 liczy termin od zeznania z art. 73 § 2 pkt 1, a art. 78 § 4 ciągnie oprocentowanie do zwrotu.
    dane = _dane(Z.ZEZNANIE, date(2026, 3, 31), zeznanie=date(2026, 3, 31), zwrot=date(2026, 7, 1))
    obliczenie = _policz(dane)
    assert obliczenie.ustalenie("zdarzenie_terminu").wartosc == date(2026, 3, 31)
    pary = {(p.eli, p.jednostka) for p in obliczenie.ustalenie("przysluguje").przepisy}
    assert {("DU/1997/926", "art. 73 § 2 pkt 1"), ("DU/1997/926", "art. 78 § 4")} <= pary


def test_przyklad_4_14_wniosek_przed_1_10_2026_tsue_liczy_nowe_zasady() -> None:
    # Art. 22 DU/2026/846 obejmuje tylko nadpłatę ze skorygowanej deklaracji, więc przy orzeczeniu TSUE wniosek przed 1.10.2026 nie powoduje odmowy.
    # Termin: 30 dni od publikacji 2.10.2026 to 1.11 (niedziela), więc 2.11 (art. 12 § 5).
    dane = _dane(Z.ORZECZENIE_TK_TSUE, date(2026, 10, 1), wniosek=date(2026, 9, 30), publikacja=date(2026, 10, 2),
                 zwrot=date(2026, 10, 10))
    _sprawdz(_policz(dane), date(2026, 11, 2), 29)


def test_przyklad_4_15_zwrot_vat_odmawia_z_polem_zrodlo() -> None:
    dane = _dane(Z.ZWROT_VAT, date(2026, 10, 1), wniosek=date(2026, 10, 5), zwrot=date(2026, 10, 10))
    with pytest.raises(Odmowa) as blad:
        _policz(dane)
    assert blad.value.kod == "ordynacja.zwrot_vat"
    assert blad.value.pole == "zrodlo"
    assert ("DU/2004/535", "art. 87 ust. 2") in {(p.eli, p.jednostka) for p in blad.value.przepisy}


def test_przyklad_4_16_stwierdzenie_bez_wniosku_brak_daty() -> None:
    dane = _dane(Z.STWIERDZENIE, date(2026, 4, 1), decyzja=date(2026, 6, 1), zwrot=date(2026, 7, 1))
    with pytest.raises(Odmowa) as blad:
        _policz(dane)
    assert blad.value.kod == "ordynacja.brak_daty_nadplaty"
    assert blad.value.pole == "wniosek"
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. a") in {(p.eli, p.jednostka) for p in blad.value.przepisy}


def _podstawy_przysluguje(dane: DaneOprocentowania) -> set[tuple[str, str]]:
    return {(p.eli, p.jednostka) for p in _policz(dane).ustalenie("przysluguje").przepisy}


def test_korekta_bez_decyzji_podstawa_zalezy_od_dnia_wniosku() -> None:
    # Przed 1.10.2026 korekta bez decyzji ma art. 78 § 3 pkt 3 lit. c (DU/2025/111),
    # od 1.10.2026 pkt 3b lit. a (DU/2026/622).
    przed = _podstawy_przysluguje(
        _dane(Z.KOREKTA_BEZ_DECYZJI, date(2026, 4, 1), wniosek=date(2026, 4, 1), zwrot=date(2026, 6, 30)))
    po = _podstawy_przysluguje(
        _dane(Z.KOREKTA_BEZ_DECYZJI, date(2026, 10, 1), wniosek=date(2026, 10, 1), zwrot=date(2026, 12, 1)))
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. c") in przed
    assert ("DU/1997/926", "art. 78 § 3 pkt 3b lit. a") not in przed
    assert ("DU/1997/926", "art. 78 § 3 pkt 3b lit. a") in po
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. c") not in po


def test_stwierdzenie_podstawa_zalezy_od_dnia_wniosku() -> None:
    # Przed 1.10.2026 stwierdzenie ma lit. a (30 dni od decyzji) i lit. b (2 miesiące bez decyzji),
    # od 1.10.2026 tylko lit. a.
    przed = _podstawy_przysluguje(_dane(
        Z.STWIERDZENIE, date(2026, 4, 1), wniosek=date(2026, 4, 1), decyzja=date(2026, 6, 1),
        zwrot=date(2026, 7, 1)))
    po = _podstawy_przysluguje(_dane(
        Z.STWIERDZENIE, date(2026, 10, 1), wniosek=date(2026, 10, 1), decyzja=date(2026, 11, 1),
        zwrot=date(2026, 12, 1)))
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. b") in przed
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. b") not in po
    assert ("DU/1997/926", "art. 78 § 3 pkt 3 lit. a") in po
