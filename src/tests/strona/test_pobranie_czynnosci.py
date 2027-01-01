"""Czynność POBRANIE w szablonie: pobranie z nazwą idzie przez most okna, czyli z `data-pobranie`.

Dane są fikcyjne. Szablon renderuje się tym samym środowiskiem, co aplikacja, a makro `czynnosci` dostaje
atrapę `rama` z trybem zwykłym.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Czynnosc, RodzajCzynnosci


def _renderuj(czynnosc: Czynnosc) -> str:
    srodowisko = zbuduj_srodowisko(lambda: "csrf-testowy")
    szablon = srodowisko.from_string('{% from "skladniki.html" import czynnosci with context %}{{ czynnosci(c) }}')
    return szablon.render(rama=SimpleNamespace(tylko_odczyt=False, skroty=False), c=(czynnosc,))


def test_pobranie_z_polami_idzie_formularzem_z_data_pobranie() -> None:
    # Kody zapasowe: POST z polami i nazwą pliku. Bez `data-pobranie` WebKit zrobiłby natywne pobranie.
    html = _renderuj(
        Czynnosc(
            etykieta="Zapisz jako plik",
            adres="/logowanie/rejestracja/kody/plik",
            rodzaj=RodzajCzynnosci.POBRANIE,
            nazwa_pobrania="kody-zapasowe.txt",
            pola=(("kod", "1234"),),
        )
    )
    assert 'method="post"' in html
    assert "data-pobranie>" in html
    assert "<a " not in html


def test_pobranie_bez_pol_to_odnosnik_z_data_pobranie_i_nazwa() -> None:
    html = _renderuj(
        Czynnosc(
            etykieta="Pobierz",
            adres="/pliki/wszystkie?klucz=1",
            rodzaj=RodzajCzynnosci.POBRANIE,
            nazwa_pobrania="pliki.zip",
        )
    )
    assert '<a class="przycisk" href="/pliki/wszystkie?klucz=1" data-pobranie download="pliki.zip"' in html


def test_pobranie_bez_nazwy_to_czynnosc_lokalna_bez_mostu() -> None:
    # Otwarcie katalogu na tym komputerze nie zwraca pliku, więc nie idzie przez most.
    html = _renderuj(Czynnosc(etykieta="Pokaż", adres="/pliki/1/pokaz", rodzaj=RodzajCzynnosci.POBRANIE))
    assert "data-pobranie" not in html


@pytest.mark.parametrize(
    "czynnosc",
    [
        Czynnosc(etykieta="A", adres="/a", rodzaj=RodzajCzynnosci.POBRANIE, nazwa_pobrania="a.txt"),
        Czynnosc(
            etykieta="B", adres="/b", rodzaj=RodzajCzynnosci.POBRANIE, nazwa_pobrania="b.txt", pola=(("x", "1"),)
        ),
    ],
)
def test_kazde_pobranie_z_nazwa_ma_data_pobranie(czynnosc: Czynnosc) -> None:
    assert "data-pobranie" in _renderuj(czynnosc)
