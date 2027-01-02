"""Listy w `[dane]`: same napisy, same daty albo same tabele. Zamiana na typ pola i źródło elementu w rachunku."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path

import pytest

from przyklady.format import BladPrzykladu, Przyklad, wczytaj
from przyklady.kalkulator import sprawdz_rachunek
from przyklady.kontrola import _bez_dat, _wiersze_danych
from przyklady.uruchom import zbuduj_dane
from tests.przyklady.przyklad_tymczasowy import zapisz


class _Tryb(Enum):
    ZWYKLY = "ZWYKLY"
    SKROCONY = "SKROCONY"


@dataclass(frozen=True, slots=True)
class _Dane:
    miesiace: tuple[int, ...]
    dowody: tuple[str, ...]
    terminy: tuple[date, ...]
    tryb: tuple[_Tryb, ...]


def _wczytaj(tmp_path: Path, pola: tuple[str, ...], tresc: str) -> Przyklad:
    return wczytaj(zapisz(tmp_path, pola, tresc))


def test_lista_napisow_zostaje_krotka_napisow(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, ("dowody",), '[dane]\ndowody = ["R1", "R2"]\n')
    assert p.dane["dowody"] == ("R1", "R2")
    assert all(isinstance(element, str) for element in p.dane["dowody"])


def test_lista_dat_zostaje_krotka_dat(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, ("terminy",), "[dane]\nterminy = [2027-01-01, 2027-02-01]\n")
    assert p.dane["terminy"] == (date(2027, 1, 1), date(2027, 2, 1))


def test_lista_tabel_zostaje_krotka_tabel(tmp_path: Path) -> None:
    tresc = (
        "[dane]\n"
        '[[dane.koszty]]\nrodzaj = "A"\nkwota = "10"\n\n'
        '[[dane.koszty]]\nrodzaj = "B"\nkwota = "20"\n'
    )
    p = _wczytaj(tmp_path, ("koszty",), tresc)
    assert len(p.dane["koszty"]) == 2
    assert p.dane["koszty"][1]["kwota"] == "20"


def test_pusta_lista_jest_pusta_krotka(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, ("dowody",), "[dane]\ndowody = []\n")
    assert p.dane["dowody"] == ()


def test_lista_mieszana_jest_bledem_z_nazwa_pola(tmp_path: Path) -> None:
    with pytest.raises(BladPrzykladu) as blad:
        _wczytaj(tmp_path, ("miesiace",), '[dane]\nmiesiace = ["1", 2]\n')
    assert blad.value.pole == "dane.miesiace"


def test_liczba_bez_cudzyslowu_w_liscie_jest_bledem(tmp_path: Path) -> None:
    with pytest.raises(BladPrzykladu) as blad:
        _wczytaj(tmp_path, ("miesiace",), "[dane]\nmiesiace = [1, 2]\n")
    assert blad.value.pole == "dane.miesiace"


def test_zbuduj_dane_zamienia_napisy_na_typy_pola() -> None:
    dane = zbuduj_dane(
        _Dane,
        {
            "miesiace": ("1", "2"),
            "dowody": ("R1",),
            "terminy": (date(2027, 1, 1),),
            "tryb": ("ZWYKLY",),
        },
    )
    assert dane.miesiace == (1, 2)
    assert all(type(element) is int for element in dane.miesiace)
    assert dane.dowody == ("R1",)
    assert dane.terminy == (date(2027, 1, 1),)
    assert dane.tryb == (_Tryb.ZWYKLY,)


def test_zbuduj_dane_napis_bez_liczby_w_polu_int_jest_bledem() -> None:
    with pytest.raises(ValueError, match="miesiace"):
        zbuduj_dane(_Dane, {"miesiace": ("R1",), "dowody": (), "terminy": (), "tryb": ()})


def test_zbuduj_dane_nieznany_czlon_enum_jest_bledem() -> None:
    with pytest.raises(ValueError, match="tryb"):
        zbuduj_dane(_Dane, {"miesiace": (), "dowody": (), "terminy": (), "tryb": ("NIEZNANY",)})


def test_zly_czlon_enum_podaje_nazwe_czlonka() -> None:
    # Enum wpisuje się nazwą członka, a wartość, np. liczba, nie wystarcza.
    with pytest.raises(ValueError, match="Wpisz nazwę członka, np. ZWYKLY, a nie jego wartość"):
        zbuduj_dane(_Dane, {"miesiace": (), "dowody": (), "terminy": (), "tryb": ("7",)})


_RACHUNEK_Z_ELEMENTEM = (
    "[dane]\nmiesiace = [\"1\", \"2\"]\ndowody = [\"R1\"]\n"
    "[[pominiete]]\npole = \"dowody\"\npowod = \"Dowody nie wchodzą do rachunku.\"\npodstawy = []\n"
    "[[rachunek]]\nkrok = \"drugi\"\ndzialanie = \"przyjmij\"\n"
    "z = [\"dane.miesiace.1\"]\nwynik = \"{wynik}\"\npodstawy = []\n"
)


def test_kalkulator_czyta_element_listy_jako_kwote(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, ("miesiace", "dowody"), _RACHUNEK_Z_ELEMENTEM.format(wynik="2"))
    assert sprawdz_rachunek(p) == ()


def test_kalkulator_zly_element_listy_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, ("miesiace", "dowody"), _RACHUNEK_Z_ELEMENTEM.format(wynik="3"))
    bledy = sprawdz_rachunek(p)
    assert bledy and "wyliczono 2, zapisano 3" in bledy[0]


def test_zaslon_wypisuje_kazdy_element_listy_napisow() -> None:
    assert _wiersze_danych({"dowody": ("R1", "R2")}) == ["dowody.0 = R1", "dowody.1 = R2"]


def test_porownanie_pary_pomija_daty_w_liscie_i_zachowuje_napisy() -> None:
    # Daty są pomijane w porównaniu pary, a napisy zostają.
    wynik = _bez_dat({"terminy": (date(2027, 1, 1),), "dowody": ("R1",)})
    assert wynik == {"terminy": (), "dowody": ("R1",)}
