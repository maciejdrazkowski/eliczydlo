"""Sprawozdanie o terminach zapłaty: punkty „Przyjęcie” N11-3-2 (przykłady 001 do 008, zobowiązania, zapis i operacja).

Przepisy są z `wczytaj()`, więc termin z wpisu w D `ordynacja.toml` jest sprawdzany tam, gdzie leży. Wartości
oczekiwane są przepisane z opisu kroku i z przykładów, a nie wyliczone przez kod.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import usluga_sprawozdanie as usluga
from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania, OznaczSprawozdanie
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OPERACJE
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import KLUCZ_TERMINU, KLUCZ_WYBORU, SPRAWOZDANIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
PRZEPISY = wczytaj()
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
KWIECIEN_2027 = Okres(date(2027, 4, 1), date(2027, 4, 30))
MAJ_2027 = Okres(date(2027, 5, 1), date(2027, 5, 31))


def _firma(cechy: Cechy, od: date = date(2022, 1, 1)) -> Firma:
    return replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=od, do=None), cechy=cechy),))


def _regula(rok: int, dane: DaneSprawozdania, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    return policz(SPRAWOZDANIE, dane, cechy=cechy, na_dzien=date(rok, 12, 31), przepisy=PRZEPISY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "sprawozdanie.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=_firma(SPOLKA_ZOO), zegar=zegar)


def _zapisz(k: Kontekst, rok: int, na_liscie: bool, wylaczony: bool) -> None:
    usluga.oznacz_sprawozdanie(k, OznaczSprawozdanie(rok=rok, na_liscie=na_liscie, wylaczony=wylaczony))


# Przykłady 001 do 008 z tabeli reguły (data na_dzien: 31.12 roku danych).


def test_001_lista_tak_za_2026_sklada_sie_do_30_04_2027() -> None:
    wynik = _regula(2026, DaneSprawozdania(na_liscie=True, wylaczony=False))
    assert wynik.ustalenie("skladane").wartosc is True
    termin = wynik.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2027, 4, 30)


def test_002_lista_tak_za_2027_termin_30_04_2028_bez_przesuniecia_na_niedziele() -> None:
    wynik = _regula(2027, DaneSprawozdania(na_liscie=True, wylaczony=False))
    termin = wynik.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2028, 4, 30)
    assert termin.dzien == termin.dzien_ustawowy


def test_003_lista_nie_nie_sklada_sie() -> None:
    wynik = _regula(2026, DaneSprawozdania(na_liscie=False, wylaczony=False))
    assert wynik.ustalenie("skladane").wartosc is False
    assert wynik.termin(KLUCZ_TERMINU) is None


def test_004_wylaczony_nie_sklada_sie_mimo_listy() -> None:
    wynik = _regula(2026, DaneSprawozdania(na_liscie=True, wylaczony=True))
    assert wynik.ustalenie("skladane").wartosc is False
    assert wynik.termin(KLUCZ_TERMINU) is None


def test_005_brak_odpowiedzi_to_odmowa_z_polem_na_liscie() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(2026, DaneSprawozdania(na_liscie=None, wylaczony=False))
    assert blad.value.kod == "ordynacja.sprawozdanie_brak_danych"
    assert blad.value.pole == "na_liscie"


def test_006_najstarszy_rok_2024_sklada_sie_do_30_04_2025() -> None:
    wynik = _regula(2024, DaneSprawozdania(na_liscie=True, wylaczony=False))
    termin = wynik.termin(KLUCZ_TERMINU)
    assert termin is not None
    assert termin.dzien == date(2025, 4, 30)


def test_007_rok_2022_przed_regula_to_odmowa_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(2022, DaneSprawozdania(na_liscie=True, wylaczony=False))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_008_jdg_dostaje_brak_nie_dotyczy() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(2026, DaneSprawozdania(na_liscie=True, wylaczony=False), cechy=JDG)
    assert blad.value.kod == "ordynacja.sprawozdanie_nie_dotyczy"


# Zobowiązania za kwiecień 2027: termin 30.04.2027 należy do rachunku za rok 2026.


def test_zobowiazanie_tak_za_2026_daje_zlozenie_z_terminem_30_04_2027(k: Kontekst) -> None:
    _zapisz(k, 2026, True, False)
    zobowiazania = usluga.zobowiazania_sprawozdania(k, KWIECIEN_2027)
    assert len(zobowiazania) == 1
    pozycja = zobowiazania[0]
    assert pozycja.klucz == KLUCZ_WYBORU
    assert pozycja.nazwa == "Złóż sprawozdanie o terminach zapłaty"
    assert pozycja.termin.dzien == date(2027, 4, 30)
    assert pozycja.encja == "rok"
    assert pozycja.encja_id == "2026"
    assert pozycja.kwota is None
    assert pozycja.zalatwiono is None


def test_zobowiazanie_bez_odpowiedzi_daje_sprawdz_z_terminem(k: Kontekst) -> None:
    zobowiazania = usluga.zobowiazania_sprawozdania(k, KWIECIEN_2027)
    assert len(zobowiazania) == 1
    pozycja = zobowiazania[0]
    assert pozycja.nazwa == "Sprawdź, czy składasz sprawozdanie o terminach zapłaty"
    assert pozycja.termin.dzien == date(2027, 4, 30)
    assert pozycja.encja_id == "2026"


@pytest.mark.parametrize(("na_liscie", "wylaczony"), [(False, False), (True, True)])
def test_zobowiazanie_nie_i_wylaczony_nie_daje_pozycji(k: Kontekst, na_liscie: bool, wylaczony: bool) -> None:
    _zapisz(k, 2026, na_liscie, wylaczony)
    assert usluga.zobowiazania_sprawozdania(k, KWIECIEN_2027) == ()


def test_zobowiazanie_jdg_nie_dostaje_pozycji(k: Kontekst) -> None:
    jdg = replace(k, firma=_firma(JDG))
    assert usluga.zobowiazania_sprawozdania(jdg, KWIECIEN_2027) == ()


def test_zobowiazanie_spolka_zalozona_1_02_2027_nie_dostaje_pozycji_za_2026(k: Kontekst) -> None:
    nowa = replace(k, firma=_firma(SPOLKA_ZOO, od=date(2027, 2, 1)))
    assert usluga.zobowiazania_sprawozdania(nowa, KWIECIEN_2027) == ()


def test_zobowiazanie_okres_maj_2027_nie_dostaje_pozycji(k: Kontekst) -> None:
    assert usluga.zobowiazania_sprawozdania(k, MAJ_2027) == ()


def test_zapis_nie_po_tak_usuwa_pozycje_i_zostawia_jedno_czynne_oswiadczenie(k: Kontekst) -> None:
    _zapisz(k, 2026, True, False)
    _zapisz(k, 2026, False, False)
    assert usluga.zobowiazania_sprawozdania(k, KWIECIEN_2027) == ()
    assert usluga.sprawozdanie(k, 2026).skladane is False


# Odpowiedź i jej zapis.


def test_sprawozdanie_po_tak_sklada_sie_z_terminem(k: Kontekst) -> None:
    _zapisz(k, 2026, True, False)
    wynik = usluga.sprawozdanie(k, 2026)
    assert wynik.skladane is True
    assert wynik.termin is not None
    assert wynik.termin.dzien == date(2027, 4, 30)


def test_sprawozdanie_bez_odpowiedzi_to_odmowa_brak_danych(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie(k, 2026)
    assert blad.value.kod == "ordynacja.sprawozdanie_brak_danych"
    assert blad.value.pole == "na_liscie"


def test_zapis_za_rok_2028_przy_zegarze_20_01_2027_to_przyszly_rok(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2028, True, False)
    assert blad.value.kod == "ordynacja.sprawozdanie_przyszly_rok"
    assert blad.value.pole == "rok"


def test_zapis_dla_jdg_odmawia(k: Kontekst) -> None:
    jdg = replace(k, firma=_firma(JDG))
    with pytest.raises(Odmowa) as blad:
        _zapisz(jdg, 2026, True, False)
    assert blad.value.kod == "ordynacja.sprawozdanie_nie_dotyczy"


def test_operacja_oznacz_ma_pola_z_polecenia() -> None:
    operacja = OPERACJE[0]
    assert operacja.klucz == "ordynacja.sprawozdanie_oznacz"
    assert operacja.polecenie is OznaczSprawozdanie
    assert [pole.nazwa for pole in operacja.pola] == ["rok", "na_liscie", "wylaczony"]
    assert operacja.cofniecie == "Zapisz odpowiedź jeszcze raz z inną wartością."
