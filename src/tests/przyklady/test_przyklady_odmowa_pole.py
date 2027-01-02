"""Pole odmowy: brak odpowiedzi w tabeli (punkt 3) i szukanie w `[dane.polecenie]` (punkt 4).

Kalkulator widzi dane, a typ pola sprawdza `_bledy_pola_odmowy_typu` na dataclassie reguły.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from przyklady.format import Przyklad, rozwin_pole_odmowy, wczytaj
from przyklady.kalkulator import sprawdz_rachunek
from przyklady.uruchom import _bledy_pola_odmowy_typu
from tests.przyklady.przyklad_tymczasowy import zapisz


@dataclass(frozen=True, slots=True)
class _Wydatek:
    kwota: Decimal
    orzeczenie: str | None


@dataclass(frozen=True, slots=True)
class _Dane:
    wydatki: tuple[_Wydatek, ...]


@dataclass(frozen=True, slots=True)
class _Pozycja:
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class _Polecenie:
    pozycje: tuple[_Pozycja, ...]
    kurs: str | None


@dataclass(frozen=True, slots=True)
class _DaneDekretu:
    polecenie: _Polecenie


_WYDATKI = (
    "[dane]\n"
    '[[dane.wydatki]]\nkwota = "10"\n\n'
    '[[dane.wydatki]]\nkwota = "20"\norzeczenie = "TAK"\n'
)

_POLECENIE = (
    "[dane]\n"
    "[dane.polecenie]\n"
    "[[dane.polecenie.pozycje]]\n"
    'kwota = "10"\n'
)


def _odmowa(pole: str) -> str:
    return f'[odmowa]\nkod = "kod.x"\npole = "{pole}"\nz = []\npodstawy = []\n'


def _wczytaj(tmp_path: Path, pole: str, tresc: str, pola: tuple[str, ...]) -> Przyklad:
    return wczytaj(zapisz(tmp_path, pola, tresc, odmowa=_odmowa(pole)))


# Punkt 3: brak odpowiedzi w tabeli.


def test_brak_odpowiedzi_w_tabeli_przechodzi_kalkulator(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "wydatki.0.orzeczenie", _WYDATKI, ("wydatki",))
    assert sprawdz_rachunek(p) == ()


def test_brak_odpowiedzi_w_tabeli_dopuszcza_none_w_typie(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "wydatki.0.orzeczenie", _WYDATKI, ("wydatki",))
    assert _bledy_pola_odmowy_typu(p, _Dane) == []


def test_pole_spoza_istniejacego_wiersza_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "wydatki.5.orzeczenie", _WYDATKI, ("wydatki",))
    bledy = sprawdz_rachunek(p)
    assert bledy and "odmowa.pole: wydatki.5.orzeczenie" in bledy[0]


def test_pole_bez_tabeli_nadrzednej_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "orzeczenie", _WYDATKI, ("wydatki",))
    bledy = sprawdz_rachunek(p)
    assert bledy and "odmowa.pole: orzeczenie" in bledy[0]


def test_nieistniejaca_nazwa_pola_w_typie_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "wydatki.0.orzeczena", _WYDATKI, ("wydatki",))
    assert sprawdz_rachunek(p) == ()
    bledy = _bledy_pola_odmowy_typu(p, _Dane)
    assert bledy and "pola orzeczena nie ma w _Wydatek" in bledy[0]


def test_brak_wpisu_pola_bez_none_w_typie_jest_bledem(tmp_path: Path) -> None:
    # Wiersz bez `kwota`, a `kwota` nie dopuszcza braku: to nie jest brak odpowiedzi.
    p = _wczytaj(tmp_path, "wydatki.0.kwota", _WYDATKI.replace('kwota = "10"\n', "", 1), ("wydatki",))
    bledy = _bledy_pola_odmowy_typu(p, _Dane)
    assert bledy and "pole kwota nie ma wpisu, a nie dopuszcza braku" in bledy[0]


def test_pole_z_wartoscia_nie_wymaga_none(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "wydatki.1.kwota", _WYDATKI, ("wydatki",))
    assert _bledy_pola_odmowy_typu(p, _Dane) == []


# Punkt 4: pole odmowy szuka się w `[dane.polecenie]`.


def test_rozwin_pole_odmowy_idzie_do_polecenia() -> None:
    dane = {"polecenie": {"pozycje": ()}}
    assert rozwin_pole_odmowy(dane, (), "pozycje.0.kwota") == ("polecenie", "pozycje", "0", "kwota")


def test_rozwin_pole_odmowy_nie_rusza_pola_w_danych_ani_w_brak() -> None:
    assert rozwin_pole_odmowy({"kwota": "1", "polecenie": {}}, (), "kwota") == ("kwota",)
    assert rozwin_pole_odmowy({"polecenie": {}}, ("kwota",), "kwota") == ("kwota",)


def test_polecenie_przechodzi_kalkulator_dla_pozycji(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "pozycje.0.kwota", _POLECENIE, ("polecenie",))
    assert sprawdz_rachunek(p) == ()


def test_polecenie_brak_odpowiedzi_przechodzi_kalkulator_i_typ(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "kurs", _POLECENIE, ("polecenie",))
    assert sprawdz_rachunek(p) == ()
    assert _bledy_pola_odmowy_typu(p, _DaneDekretu) == []


def test_polecenie_bez_takiej_pozycji_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "pozycje.3.kwota", _POLECENIE, ("polecenie",))
    bledy = sprawdz_rachunek(p)
    assert bledy and "odmowa.pole: pozycje.3.kwota" in bledy[0]


def test_polecenie_nieistniejace_pole_w_typie_jest_bledem(tmp_path: Path) -> None:
    p = _wczytaj(tmp_path, "kursu", _POLECENIE, ("polecenie",))
    bledy = _bledy_pola_odmowy_typu(p, _DaneDekretu)
    assert bledy and "pola kursu nie ma w _Polecenie" in bledy[0]
