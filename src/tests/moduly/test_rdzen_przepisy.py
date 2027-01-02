"""Przepis dla użytkownika na danych z repozytorium: wartość, brzmienie, termin i braki na rok."""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.rdzen.przepisy import (
    BrakiRoku,
    BrakPrzepisu,
    PokazPrzepis,
    WynikPrzepisu,
    _opis_wzoru,
    braki_przepisow,
    pokaz_przepis,
)
from eliczydlo.przepisy.terminy import DataRoku, DzienMiesiaca, JednostkaOdstepu, Odstep, Przesuniecie, TegoDnia
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Przepisy, Tabela, Termin, Wartosc, Stosowanie
from tests.atrapy.kontekst import kontekst_testowy

GDZIE_SZUKAC_PLACY = "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu na dany rok"
PODSTAWA_STAWKI = Podstawa(eli="DU/1991/350", jednostka="art. 30c ust. 1")
# Drugą podstawę stawki liniowej ma fakt w `pit.toml`: przepis o wejściu w życie ustawy z 2003 r.
PODSTAWA_WEJSCIA = Podstawa(eli="DU/2003/1956", jednostka="art. 25")


class _Brzmienia:
    """Odczyt z danych. Treść zwraca tylko dla podstawy `odpowiedz`, a dla pozostałych i przy `None` brak treści."""

    def __init__(self, zrodlo: ZbiorPrzepisow, odpowiedz: Brzmienie | None) -> None:
        self._zrodlo = zrodlo
        self._odpowiedz = odpowiedz
        self.stan_prawny = zrodlo.stan_prawny

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        return self._zrodlo.wartosc(klucz, dzien)

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        return self._zrodlo.wartosci(klucz, okres)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return self._zrodlo.tabela(klucz, dzien)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        return self._zrodlo.termin(klucz, zdarzenie, wersja_na)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        return self._zrodlo.obowiazuje(klucz, dzien)

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        if self._odpowiedz is None or podstawa != self._odpowiedz.podstawa:
            raise Odmowa(
                kod="przepisy.brak_brzmienia",
                komunikat=f"Nie mamy treści {podstawa.jednostka}.",
                co_dalej="Wczytaj tekst aktu.",
                przepisy=(podstawa,),
            )
        return self._odpowiedz


def _kontekst(przepisy: Przepisy | None = None) -> Kontekst:
    k = kontekst_testowy(sqlite3.connect(":memory:"))
    return dataclasses.replace(k, przepisy=wczytaj() if przepisy is None else przepisy)


def _pokaz(klucz: str, dzien: date, przepisy: Przepisy | None = None) -> WynikPrzepisu:
    return pokaz_przepis(_kontekst(przepisy), PokazPrzepis(klucz=klucz, eli=None, jednostka=None, dzien=dzien))


def test_stawka_liniowa_na_31_12_2026_daje_0_19_z_art_30c_ust_1() -> None:
    wynik = _pokaz("pit.liniowy_stawka", date(2026, 12, 31))
    assert wynik.odmowa is None
    assert [wartosc.wartosc for wartosc in wynik.wartosci] == [Decimal("0.19")]
    assert PODSTAWA_STAWKI in wynik.wartosci[0].podstawy


def test_placa_minimalna_na_1_01_2028_daje_brak_wartosci() -> None:
    wynik = _pokaz("rdzen.minimalne_wynagrodzenie", date(2028, 1, 1))
    assert wynik.wartosci == ()
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "przepisy.brak_wartosci"
    assert wynik.odmowa.co_dalej == GDZIE_SZUKAC_PLACY


def test_brak_wartosci_na_2028_jest_w_brakach_z_gdzie_szukac() -> None:
    wynik = braki_przepisow(_kontekst(), BrakiRoku(rok=2028))
    assert [b for b in wynik.braki if b.klucz == "rdzen.minimalne_wynagrodzenie"] == [
        BrakPrzepisu(
            klucz="rdzen.minimalne_wynagrodzenie",
            nazwa="Minimalne wynagrodzenie za pracę",
            od=date(2028, 1, 1),
            dotyczy="",
            gdzie_szukac=GDZIE_SZUKAC_PLACY,
        )
    ]


def test_placa_minimalna_na_2027_nie_jest_brakiem() -> None:
    wynik = braki_przepisow(_kontekst(), BrakiRoku(rok=2027))
    assert all(b.klucz != "rdzen.minimalne_wynagrodzenie" for b in wynik.braki)


def test_brak_tresci_zostaje_w_braki_brzmien_a_wartosc_sie_pokazuje() -> None:
    wynik = _pokaz("pit.liniowy_stawka", date(2026, 12, 31), _Brzmienia(wczytaj(), None))
    assert [wartosc.wartosc for wartosc in wynik.wartosci] == [Decimal("0.19")]
    assert wynik.odmowa is None
    assert wynik.brzmienia == ()
    assert wynik.braki_brzmien == (PODSTAWA_STAWKI, PODSTAWA_WEJSCIA)


def test_znana_tresc_jednostki_trafia_do_brzmien() -> None:
    # Tekst jest fikcyjny, bo test sprawdza tylko przekazanie treści do wyniku.
    brzmienie = Brzmienie(
        podstawa=PODSTAWA_STAWKI,
        jednostka="art. 30c ust. 1",
        tresc="Tekst testowy.",
        eli_tekstu="DU/2026/592",
        stan_prawny=date(2026, 4, 1),
        sha256="0" * 64,
    )
    wynik = _pokaz("pit.liniowy_stawka", date(2026, 12, 31), _Brzmienia(wczytaj(), brzmienie))
    assert wynik.brzmienia == (brzmienie,)
    assert wynik.braki_brzmien == (PODSTAWA_WEJSCIA,)


def test_termin_opisuje_wzor_slowami() -> None:
    wynik = _pokaz("rdzen.dzien_roboczy", date(2026, 12, 31))
    assert wynik.termin_opis == (
        "Dzień zdarzenia; gdy wypada w dzień niebędący dniem roboczym, przesuwa się na następny dzień roboczy."
    )


def test_opis_wzoru_odmienia_liczby_i_nazwy_miesiecy() -> None:
    assert _opis_wzoru(DzienMiesiaca(miesiecy_po=1, dzien=20), Przesuniecie.BRAK, None) == (
        "20. dnia miesiąca, 1 miesiąc po zdarzeniu; bez przesunięcia na dzień roboczy."
    )
    assert _opis_wzoru(DataRoku(lat_po=0, miesiac=12, dzien=None), Przesuniecie.BRAK, None) == (
        "Ostatni dzień grudnia roku zdarzenia; bez przesunięcia na dzień roboczy."
    )
    assert _opis_wzoru(Odstep(JednostkaOdstepu.DNI, 1, False), Przesuniecie.BRAK, None) == (
        "1 dzień po zdarzeniu; bez przesunięcia na dzień roboczy."
    )
    assert _opis_wzoru(Odstep(JednostkaOdstepu.DNI_ROBOCZE, 22, False), Przesuniecie.BRAK, None) == (
        "22 dni robocze po zdarzeniu; bez przesunięcia na dzień roboczy."
    )
    assert _opis_wzoru(Odstep(JednostkaOdstepu.DNI, 12, True), Przesuniecie.BRAK, None) == (
        "12 dni przed zdarzeniem; bez przesunięcia na dzień roboczy."
    )


def test_najwczesniej_dopisuje_drugi_wzor() -> None:
    opis = _opis_wzoru(TegoDnia(), Przesuniecie.POPRZEDNI_ROBOCZY, Odstep(JednostkaOdstepu.DNI, 1, False))
    assert opis == (
        "Dzień zdarzenia; gdy wypada w dzień niebędący dniem roboczym, przesuwa się na poprzedni dzień roboczy;"
        " najwcześniej 1 dzień po zdarzeniu."
    )


@pytest.mark.parametrize(
    "przepis",
    [
        PokazPrzepis(klucz="pit.liniowy_stawka", eli="DU/1991/350", jednostka="art. 30c ust. 1", dzien=date(2026, 12, 31)),
        PokazPrzepis(klucz=None, eli=None, jednostka=None, dzien=date(2026, 12, 31)),
        PokazPrzepis(klucz=None, eli="DU/1991/350", jednostka=None, dzien=date(2026, 12, 31)),
        PokazPrzepis(klucz="pit.liniowy_stawka", eli=None, jednostka="art. 30c ust. 1", dzien=date(2026, 12, 31)),
    ],
)
def test_zle_wskazanie_przepisu_to_odmowa_wejscia(przepis: PokazPrzepis) -> None:
    with pytest.raises(Odmowa) as blad:
        pokaz_przepis(_kontekst(), przepis)
    assert blad.value.kod == "rdzen.przepis_wejscie"


def test_nieznany_klucz_to_odmowa_przepis_nieznany() -> None:
    with pytest.raises(Odmowa) as blad:
        _pokaz("rdzen.nie_ma_takiego", date(2026, 12, 31))
    assert blad.value.kod == "rdzen.przepis_nieznany"


def test_braki_wymagaja_zbioru_przepisow() -> None:
    # Odczyt testowy nie ma listy kluczy, więc braki z niego to błąd programu, nie odmowa.
    with pytest.raises(ValueError):
        braki_przepisow(kontekst_testowy(sqlite3.connect(":memory:")), BrakiRoku(rok=2028))


class _PrzepisSprzed:
    """Przepis, który istnieje, ale w dniu pytania jeszcze nie obowiązywał. Zna go tylko `obowiazuje`."""

    stan_prawny = date(2026, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        raise KeyError(klucz)

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise KeyError(klucz)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise KeyError(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise KeyError(klucz)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        return Stosowanie(
            klucz=klucz, nazwa="Stawka liniowa", obowiazuje=False, okno=None, podstawy=(PODSTAWA_STAWKI,)
        )

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise Odmowa(
            kod="przepisy.brak_brzmienia",
            komunikat="Nie mamy treści.",
            co_dalej="Wczytaj tekst aktu.",
            przepisy=(podstawa,),
        )


def test_przepis_spoza_obowiazywania_daje_odmowe_z_kodem_nie_obowiazuje() -> None:
    wynik = _pokaz("pit.liniowy_stawka", date(2020, 1, 1), _PrzepisSprzed())
    assert wynik.nazwa == "Stawka liniowa"
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "przepisy.nie_obowiazuje"
