"""Typy pól `[dane]`: napis z cyframi zostaje napisem, tabela i lista pola są sprawdzane z nazwą pola.

Przykład powstaje w katalogu tymczasowym, więc test nie zależy od plików modułów.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.silnik.okres import Okres
from przyklady.format import OdmowaPrzykladu, Przyklad, wczytaj
from przyklady.kalkulator import sprawdz_rachunek
from przyklady.uruchom import _bledy_pola_odmowy_typu, zbuduj_dane


@dataclass(frozen=True, slots=True)
class _Dane:
    regon: str
    kwota: Decimal
    miesiac: Okres
    kody: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Pakiet:
    nazwa: str
    miesiac: Okres


@dataclass(frozen=True, slots=True)
class _Koszt:
    rodzaj: str


@dataclass(frozen=True, slots=True)
class _Koszty:
    koszty: tuple[_Koszt, ...]


def _przyklad_testowy(katalog: Path) -> Path:
    """Zapisuje przykład z REGON z zerem na początku, tabelą dla pola dataclass i odmową na polu tabeli."""
    reguła = katalog / "testmod" / "regula"
    reguła.mkdir(parents=True)
    (reguła / "opis.toml").write_text(
        'pytanie = "Czy numer zostaje napisem?"\n'
        'dzien = "koniec_roku_podatkowego"\n'
        "[pola]\n"
        'regon = "REGON"\n'
        'miesiac = "Okres"\n'
        "[kwoty]\n"
        "[ustalenia]\n"
        '[odmowy]\n"kod.x" = "Gdy okres jest pusty."\n',
        encoding="utf-8",
    )
    (reguła / "001.toml").write_text(
        'opis = "REGON z zerem i okres jako tabela."\n'
        "na_dzien = 2027-03-31\n"
        "[cechy]\n"
        'forma = "JDG"\nksiega = "KPIR"\nopodatkowanie = "SKALA"\nvat = "CZYNNY"\n'
        "[dane]\n"
        'regon = "012345678"\n'
        "[dane.miesiac]\n"
        "od = 2027-01-01\n"
        "do = 2027-01-31\n"
        "[[pominiete]]\n"
        'pole = "regon"\npowod = "Numer nie wchodzi do rachunku."\npodstawy = [1]\n'
        "[[pominiete]]\n"
        'pole = "miesiac"\npowod = "Okres nie wchodzi do rachunku."\npodstawy = [1]\n'
        "[odmowa]\n"
        'kod = "kod.x"\npole = "miesiac.od"\nz = []\npodstawy = [1]\n'
        '[[podstawa]]\neli = "DU/1991/350"\njednostka = "art. 1"\ncytat = "przykladowy tekst"\n',
        encoding="utf-8",
    )
    return reguła / "001.toml"


def _wczytany(tmp_path: Path) -> Przyklad:
    return wczytaj(_przyklad_testowy(tmp_path))


def test_napis_z_cyframi_zostaje_napisem_w_polu_str(tmp_path: Path) -> None:
    p = _wczytany(tmp_path)
    assert p.dane["regon"] == "012345678"
    assert isinstance(p.dane["regon"], str)


def test_napis_z_cyframi_w_polu_str_zachowuje_zero_na_poczatku() -> None:
    dane = zbuduj_dane(_Dane, {"regon": "012345678", "kwota": "100.50", "miesiac": {"od": date(2027, 1, 1), "do": date(2027, 1, 31)}, "kody": ("a",)})
    assert dane.regon == "012345678"


def test_kwota_w_polu_decimal_nadal_jest_kwota() -> None:
    dane = zbuduj_dane(_Dane, {"regon": "1", "kwota": "100.50", "miesiac": {"od": date(2027, 1, 1), "do": date(2027, 1, 31)}, "kody": ()})
    assert dane.kwota == Decimal("100.50")
    assert isinstance(dane.kwota, Decimal)


def test_tabela_dla_pola_dataclass_staje_sie_okresem(tmp_path: Path) -> None:
    p = _wczytany(tmp_path)
    assert p.dane["miesiac"]["od"] == date(2027, 1, 1)
    dane = zbuduj_dane(_Pakiet, {"nazwa": "012", "miesiac": p.dane["miesiac"]})
    assert dane.miesiac == Okres(date(2027, 1, 1), date(2027, 1, 31))


def test_lista_pozostaje_krotka_tabel() -> None:
    dane = zbuduj_dane(_Dane, {"regon": "1", "kwota": "1", "miesiac": {"od": date(2027, 1, 1), "do": date(2027, 1, 31)}, "kody": ("a", "b")})
    assert dane.kody == ("a", "b")


def test_lista_zamiast_tabeli_jest_bledem_z_nazwa_pola() -> None:
    with pytest.raises(ValueError, match="Pole miesiac ma być tabelą"):
        zbuduj_dane(_Pakiet, {"nazwa": "012", "miesiac": ({"od": date(2027, 1, 1), "do": date(2027, 1, 31)},)})


def test_tabela_zamiast_listy_jest_bledem_z_nazwa_pola() -> None:
    with pytest.raises(ValueError, match="Pole kody ma być listą"):
        zbuduj_dane(_Dane, {"regon": "1", "kwota": "1", "miesiac": {"od": date(2027, 1, 1), "do": date(2027, 1, 31)}, "kody": {"od": date(2027, 1, 1)}})


def test_odmowa_z_polem_tabeli_przechodzi_rachunek(tmp_path: Path) -> None:
    # Pole odmowy `miesiac.od` istnieje w [dane], a `miesiac` jest używany także przez [[pominiete]].
    assert sprawdz_rachunek(_wczytany(tmp_path)) == ()


def test_pole_odmowy_elementu_listy_sprawdza_pole_dataklasy(tmp_path: Path) -> None:
    # Pole odmowy w elemencie listy: istniejące pole dataklasy przechodzi, a brak takiego pola to błąd z jego nazwą.
    p = _wczytany(tmp_path)
    dane = {"koszty": ({"rodzaj": "materialy"},)}

    def z_polem(pole: str) -> Przyklad:
        odmowa = OdmowaPrzykladu(kod="kod.x", pole=pole, z=(), podstawy=())
        return replace(p, dane=dane, oczekiwane=replace(p.oczekiwane, odmowa=odmowa))

    assert _bledy_pola_odmowy_typu(z_polem("koszty.0.rodzaj"), _Koszty) == []
    bledy = _bledy_pola_odmowy_typu(z_polem("koszty.0.brak"), _Koszty)
    assert bledy and "odmowa.pole: koszty.0.brak" in bledy[0]


def test_pole_odmowy_spoza_tabeli_jest_bledem(tmp_path: Path) -> None:
    # Kalkulator nie zna typów reguły, więc pole bez wpisu w dataklasie zgłasza kontrola typu w `uruchom`.
    plik = _przyklad_testowy(tmp_path)
    plik.write_text(plik.read_text(encoding="utf-8").replace('pole = "miesiac.od"', 'pole = "miesiac.brak"'), encoding="utf-8")
    bledy = _bledy_pola_odmowy_typu(wczytaj(plik), _Dane)
    assert bledy and "odmowa.pole: miesiac.brak" in bledy[0]
