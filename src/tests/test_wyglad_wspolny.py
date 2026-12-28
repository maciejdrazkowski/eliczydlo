"""Okno i strona mają jeden zestaw kolorów.

Wartości tokenów z `eliczydlo.gui.styl` muszą być takie same jak zmienne
w pierwszym bloku `:root` arkusza `web/static/styl.css` (jasny motyw), inaczej
ta sama rola wyglądałaby inaczej w oknie i na stronie. Druga część pilnuje
kontrastu par tekst na tle, które program realnie składa.

Wzór kontrastu jest ten sam co w `test_gui_styl.py`, tu zapisany ponownie,
bo tamten plik wymaga PySide6, a ten test nie.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from eliczydlo.gui import styl

_CSS = (Path(__file__).resolve().parent.parent / "eliczydlo" / "web" / "static" / "styl.css").read_text(
    encoding="utf-8"
)

#: Para (token w styl.py, zmienna w styl.css). Kolor tła POWIERZCHNIA_SUBTELNA
#: to w stronie `--menu-tlo`, bo tam stoi pasek boczny.
PARY = [
    ("TLO", "tlo"),
    ("POWIERZCHNIA_SUBTELNA", "menu-tlo"),
    ("TEKST", "tekst"),
    ("TEKST_DRUGORZEDNY", "tekst-2"),
    ("AKCENT", "akcent"),
    ("OSTRZEZENIE", "uwaga"),
    ("BLAD", "blad"),
    ("OBRAMOWANIE_MOCNE", "ramka-mocna"),
]


def _pierwszy_root() -> str:
    poczatek = _CSS.index(":root {")
    return _CSS[poczatek : _CSS.index("}", poczatek)]


def _zmienna_css(nazwa: str) -> str:
    dopasowanie = re.search(rf"--{re.escape(nazwa)}:\s*(#[0-9a-fA-F]{{6}})\s*;", _pierwszy_root())
    assert dopasowanie, f"brak --{nazwa} w pierwszym bloku :root styl.css"
    return dopasowanie.group(1)


def _luminancja_kanalu(skladowa: int) -> float:
    c = skladowa / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminancja(hex_koloru: str) -> float:
    h = hex_koloru.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.2126 * _luminancja_kanalu(r) + 0.7152 * _luminancja_kanalu(g) + 0.0722 * _luminancja_kanalu(b)


def _kontrast(a: str, b: str) -> float:
    la, lb = _luminancja(a), _luminancja(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


@pytest.mark.parametrize(("token", "zmienna"), PARY)
def test_token_rowny_zmiennej_w_arkuszu_strony(token: str, zmienna: str) -> None:
    """MUTACJA: zmień `TLO` w `styl.py` albo `--tlo` w `styl.css` na inny
    kolor — test musi spaść na czerwono dla tej jednej pary."""
    assert getattr(styl, token).lower() == _zmienna_css(zmienna).lower()


def test_pary_tekstu_i_tla_maja_kontrast_wcag() -> None:
    pary = [
        (styl.OSTRZEZENIE, styl.OSTRZEZENIE_TLO),
        (styl.BLAD, styl.BLAD_TLO),
        (styl.TEKST_DRUGORZEDNY, styl.POWIERZCHNIA_SUBTELNA),
        ("#FFFFFF", styl.AKCENT),
    ]
    for tekst, tlo in pary:
        assert _kontrast(tekst, tlo) >= 4.5, (tekst, tlo, _kontrast(tekst, tlo))


def test_ramka_pola_ma_kontrast_co_najmniej_3() -> None:
    assert _kontrast(styl.OBRAMOWANIE_MOCNE, styl.TLO) >= 3.0


def test_jasny_bursztyn_nie_przechodzi_progu_ostrzezenia() -> None:
    """Dowód, że próg działa: #D97706 to kolor wypełnienia, nie tekstu,
    i jako tekst na tle ostrzeżenia nie spełnia 4,5:1."""
    assert _kontrast("#D97706", styl.OSTRZEZENIE_TLO) < 4.5


def test_opis_terminu_pokazuje_dopiski_w_kolejnych_liniach() -> None:
    """Opis terminu dopisuje zależne od stanu zdanie po znaku nowej linii (uwaga do JPK, komunikat o pozycji bez rodzaju).
    Strona ma je pokazać w kolejnej linii, a nie zwinąć do spacji. Bez `white-space: pre-line` zdania sklejają się w jedno."""
    for selektor in (".termin-opis", ".kafelek .podpis-maly"):
        bloki = re.findall(re.escape(selektor) + r"\s*\{([^}]*)\}", _CSS)
        assert any("white-space: pre-line" in blok for blok in bloki), selektor
