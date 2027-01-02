"""Terminy ZUS właściciela: składki, zgłoszenia, Mały ZUS Plus i początek chorobowego.

Oczekiwane daty są przepisane z opisu kroku N07-2-1 (przykłady T, G, M i H), a nie liczone kodem testowanym.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.zus import usluga_terminy
from eliczydlo.moduly.zus.dane_terminy import (
    DaneChorobowego,
    DaneZgloszenia,
    DrogaZgloszenia,
    Platnik,
    PlatnikSkladek,
    Zdarzenie,
)
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_ZGLOSZENIA
from eliczydlo.moduly.zus.usluga_terminy import (
    poczatek_chorobowego,
    sprawdz_platnika,
    termin_mzp,
    termin_skladek,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

KontekstDla = Callable[[Cechy], Kontekst]


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def kontekst_dla(tmp_path: Path, przepisy: ZbiorPrzepisow) -> KontekstDla:
    def zbuduj(cechy: Cechy) -> Kontekst:
        firma = Firma(
            id="firma-testowa",
            nazwa="Firma testowa",
            okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=cechy),),
        )
        return replace(kontekst_testowy(baza_testowa(tmp_path / "terminy.sqlite")), firma=firma, przepisy=przepisy)

    return zbuduj


def _dzien_terminu(wynik: Obliczenie, klucz: str) -> date:
    termin = wynik.termin(klucz)
    assert termin is not None
    return termin.dzien


def _zgloszenie(przepisy: ZbiorPrzepisow, cechy: Cechy, zdarzenie: Zdarzenie, dzien: date, mzp: bool) -> Obliczenie:
    return policz(
        WYBOR_ZGLOSZENIA,
        DaneZgloszenia(zdarzenie=zdarzenie, dzien=dzien, mzp=mzp),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=przepisy,
    )


# T: terminy składek, wybór wersji od 15. dnia następnego miesiąca.
@pytest.mark.parametrize(
    ("rok", "miesiac", "platnik", "cechy", "oczekiwany"),
    [
        (2025, 1, Platnik.FIRMA, JDG, date(2025, 2, 20)),
        (2026, 11, Platnik.FIRMA, JDG, date(2026, 12, 21)),
        (2027, 1, Platnik.FIRMA, JDG, date(2027, 2, 22)),
        (2026, 10, Platnik.FIRMA, SPOLKA_ZOO, date(2026, 11, 16)),
        (2026, 12, Platnik.WLASCICIEL, SPOLKA_ZOO, date(2027, 1, 20)),
        (2026, 12, Platnik.FIRMA, SPOLKA_ZOO, date(2027, 1, 15)),
        (2026, 12, Platnik.FIRMA, SPOLKA_CYWILNA, date(2027, 1, 20)),
    ],
)
def test_termin_skladek_wedlug_przykladow_t(
    kontekst_dla: KontekstDla,
    rok: int,
    miesiac: int,
    platnik: Platnik,
    cechy: Cechy,
    oczekiwany: date,
) -> None:
    assert termin_skladek(kontekst_dla(cechy), Okres.miesiac(rok, miesiac), platnik).dzien == oczekiwany


# G: zgłoszenia, liczone regułą wyboru, bo usługa bierze tylko powstanie obowiązku.
@pytest.mark.parametrize(
    ("cechy", "zdarzenie", "dzien", "mzp", "oczekiwany"),
    [
        (JDG, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2026, 10, 1), False, date(2026, 10, 8)),
        (JDG, Zdarzenie.WYGASNIECIE_TYTULU, date(2026, 12, 31), False, date(2027, 1, 7)),
        (JDG, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2026, 12, 5), False, date(2026, 12, 14)),
        (JDG, Zdarzenie.ZMIANA_DANYCH, date(2027, 3, 1), False, date(2027, 3, 8)),
        (JDG, Zdarzenie.ZMIANA_TYTULU, date(2027, 4, 1), False, date(2027, 4, 8)),
        (SPOLKA_ZOO, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2026, 4, 16), False, date(2026, 4, 23)),
        (JDG, Zdarzenie.ZMIANA_TYTULU, date(2027, 1, 1), True, date(2027, 2, 1)),
        (JDG, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2025, 2, 7), False, date(2025, 2, 14)),
        (JDG, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2027, 1, 2), True, date(2027, 2, 1)),
    ],
)
def test_termin_zgloszenia_wedlug_przykladow_g(
    przepisy: ZbiorPrzepisow,
    cechy: Cechy,
    zdarzenie: Zdarzenie,
    dzien: date,
    mzp: bool,
    oczekiwany: date,
) -> None:
    wynik = _zgloszenie(przepisy, cechy, zdarzenie, dzien, mzp)
    assert _dzien_terminu(wynik, "zus.termin_zgloszenia") == oczekiwany


def test_zgloszenie_powstania_daje_zua_albo_zza_i_droge_ceidg_g01(przepisy: ZbiorPrzepisow) -> None:
    wynik = _zgloszenie(przepisy, JDG, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2026, 10, 1), mzp=False)
    assert wynik.ustalenie("dokument").wartosc == "ZUA albo ZZA"
    assert wynik.ustalenie("droga").wartosc == DrogaZgloszenia.CEIDG_ALBO_ZUS.name


def test_zgloszenie_zmiany_tytulu_daje_zwua_i_zua_g05(przepisy: ZbiorPrzepisow) -> None:
    wynik = _zgloszenie(przepisy, JDG, Zdarzenie.ZMIANA_TYTULU, date(2027, 4, 1), mzp=False)
    assert wynik.ustalenie("dokument").wartosc == "ZWUA i ZUA"


def test_wspolnik_spolki_zoo_zglasza_sie_za_siebie_do_zus_g06(przepisy: ZbiorPrzepisow) -> None:
    wynik = _zgloszenie(przepisy, SPOLKA_ZOO, Zdarzenie.POWSTANIE_OBOWIAZKU, date(2026, 4, 16), mzp=False)
    assert wynik.ustalenie("droga").wartosc == DrogaZgloszenia.ZUS.name


# M: Mały ZUS Plus, M-01 do M-06 przez usługę.
@pytest.mark.parametrize(
    ("zmiana", "oczekiwany"),
    [
        (date(2027, 1, 1), date(2027, 2, 1)),
        (date(2027, 1, 23), date(2027, 2, 1)),
        (date(2028, 1, 24), date(2028, 1, 31)),
        (date(2028, 1, 25), date(2028, 2, 1)),
        (date(2027, 6, 1), date(2027, 6, 8)),
        (date(2025, 2, 10), date(2025, 2, 17)),
    ],
)
def test_termin_mzp_wedlug_przykladow_m(kontekst_dla: KontekstDla, zmiana: date, oczekiwany: date) -> None:
    assert termin_mzp(kontekst_dla(JDG), zmiana) == oczekiwany


# M-07: wspólnik spółki z o.o. nie ma Małego ZUS Plus, więc dostaje odmowę z opisu kroku.
def test_mzp_nie_dotyczy_wspolnika_spolki_zoo_m07(kontekst_dla: KontekstDla) -> None:
    with pytest.raises(Odmowa) as blad:
        termin_mzp(kontekst_dla(SPOLKA_ZOO), date(2027, 6, 1))
    assert blad.value.kod == "zus.mzp_nie_dla_wspolnika"
    assert blad.value.komunikat == "Mały ZUS Plus nie dotyczy wspólnika spółki z o.o."
    assert blad.value.co_dalej == "Zgłoś się z pełnymi składkami."


# H: początek chorobowego, H-01 do H-09.
@pytest.mark.parametrize(
    ("powstanie", "zlozono", "wskazany", "mzp", "oczekiwany"),
    [
        (date(2026, 10, 1), date(2026, 10, 7), date(2026, 10, 1), False, date(2026, 10, 1)),
        (date(2026, 10, 1), date(2026, 10, 8), date(2026, 10, 1), False, date(2026, 10, 1)),
        (date(2026, 10, 1), date(2026, 10, 9), date(2026, 10, 1), False, date(2026, 10, 9)),
        (date(2026, 10, 1), date(2026, 10, 9), date(2026, 11, 1), False, date(2026, 11, 1)),
        (date(2027, 1, 1), date(2027, 2, 1), date(2027, 1, 1), True, date(2027, 1, 1)),
        (date(2027, 1, 1), date(2027, 2, 2), date(2027, 1, 1), True, date(2027, 2, 2)),
        (date(2026, 10, 3), date(2026, 10, 12), date(2026, 10, 3), False, date(2026, 10, 3)),
        (date(2026, 10, 3), date(2026, 10, 13), date(2026, 10, 3), False, date(2026, 10, 13)),
        (date(2025, 2, 7), date(2025, 2, 14), date(2025, 2, 7), False, date(2025, 2, 7)),
    ],
)
def test_poczatek_chorobowego_wedlug_przykladow_h(
    kontekst_dla: KontekstDla,
    powstanie: date,
    zlozono: date,
    wskazany: date,
    mzp: bool,
    oczekiwany: date,
) -> None:
    dane = DaneChorobowego(powstanie=powstanie, zlozono=zlozono, wskazany_dzien=wskazany, mzp_od_stycznia=mzp)
    wynik = poczatek_chorobowego(kontekst_dla(JDG), dane)
    assert wynik.ustalenie("chorobowe_od").wartosc == oczekiwany


# Platnik składek: odmowy z tekstami z opisu kroku i przypadki poprawne.
def test_wlasciciel_bez_osoby_daje_odmowe_brak_osoby_platnika() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_platnika(PlatnikSkladek(rodzaj=Platnik.WLASCICIEL, osoba_id=None))
    assert blad.value.kod == "zus.brak_osoby_platnika"
    assert blad.value.pole == "platnik"
    assert blad.value.komunikat == "Nie wskazano, za kogo są składki."
    assert blad.value.co_dalej == "Wybierz wspólnika."


def test_firma_z_osoba_daje_odmowe_osoba_przy_firmie() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_platnika(PlatnikSkladek(rodzaj=Platnik.FIRMA, osoba_id=7))
    assert blad.value.kod == "zus.osoba_przy_firmie"
    assert blad.value.pole == "platnik"
    assert blad.value.komunikat == "Składek firmy nie przypisuje się do osoby."
    assert blad.value.co_dalej == "Zostaw pole osoby puste."


def test_platnik_z_osoba_i_firma_bez_osoby_przechodzi() -> None:
    sprawdz_platnika(PlatnikSkladek(rodzaj=Platnik.WLASCICIEL, osoba_id=7))
    sprawdz_platnika(PlatnikSkladek(rodzaj=Platnik.FIRMA, osoba_id=None))


def test_usluga_terminy_importuje_tylko_dane_i_reguly_zus() -> None:
    # Usługa czyta tylko swoje dane i reguły, bo inaczej wraca cykl między usługami zus.
    zrodlo = Path(usluga_terminy.__file__).read_text(encoding="utf-8")
    moduly = {
        wezel.module
        for wezel in ast.walk(ast.parse(zrodlo))
        if isinstance(wezel, ast.ImportFrom) and wezel.module is not None
    }
    zus = {modul for modul in moduly if modul.startswith("eliczydlo.moduly.zus")}
    assert zus == {"eliczydlo.moduly.zus.dane_terminy", "eliczydlo.moduly.zus.reguly_terminy"}
