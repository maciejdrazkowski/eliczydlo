"""Tabela pól i podsumowanie: przykłady sprawdzone na wyrenderowanym HTML."""

from __future__ import annotations

import re

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Brak,
    Para,
    Podsumowanie,
    Pole,
    Rama,
    RodzajPola,
    Szerokosc,
    TabelaPol,
    WierszPol,
)

PRZELICZ = "/op/faktury/wystaw/formularz"


def _makro(nazwa: str, argumenty: str, **kontekst: object) -> str:
    szablon = (
        '{% from "skladniki.html" import '
        + nazwa
        + " with context %}{{ "
        + nazwa
        + "("
        + argumenty
        + ") }}"
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.from_string(szablon).render(rama=Rama(), **kontekst)


def _pozycja(nr: int, nazwa: str, ilosc: str, cena: str) -> WierszPol:
    k = f"pozycje.{nr}"
    return WierszPol(
        pola=(
            Pole(f"{k}.nazwa", "Nazwa", RodzajPola.TEKST, nazwa, szerokosc=Szerokosc.L),
            Pole(f"{k}.ilosc", "Ilość", RodzajPola.LICZBA, ilosc, szerokosc=Szerokosc.XS),
            Pole(f"{k}.cena", "Cena netto", RodzajPola.KWOTA, cena, szerokosc=Szerokosc.S),
        )
    )


def _tabela(*wiersze: WierszPol) -> TabelaPol:
    return TabelaPol("pozycje", "Pozycje", wiersze, "Dodaj pozycję")


def _znacznik(html: str, pattern: str) -> str:
    dopasowanie = re.search(pattern, html)
    assert dopasowanie is not None
    return dopasowanie.group(0)


def test_dwa_wiersze_maja_usun_z_numerem_wiersza() -> None:
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(
            _pozycja(0, "Projekt strony", "1", "1 000,00"),
            _pozycja(1, "Opieka", "2", "250,00"),
        ),
        p=PRZELICZ,
    )
    assert html.count('value="usun:pozycje.') == 2
    assert 'value="usun:pozycje.0"' in html
    assert 'value="usun:pozycje.1"' in html


def test_drugi_wiersz_po_usunieciu_pierwszego_ma_klucze_pozycje_0() -> None:
    # Po usunięciu pierwszego wiersza usługa numeruje pozostałe od zera; makro rysuje klucze z Pole.klucz
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(_pozycja(0, "Opieka", "2", "250,00")),
        p=PRZELICZ,
    )
    assert 'name="pozycje.0.nazwa"' in html
    assert 'value="Opieka"' in html
    assert 'value="2"' in html
    assert 'value="250,00"' in html
    assert "pozycje.1." not in html
    assert "Projekt strony" not in html


def test_usun_i_dodaj_dzialaja_bez_javascriptu() -> None:
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(_pozycja(0, "Projekt strony", "1", "1 000,00")),
        p=PRZELICZ,
    )
    usun = _znacznik(html, r"<button[^>]*value=\"usun:pozycje\.0\"[^>]*>")
    assert 'type="submit"' in usun
    assert f'formaction="{PRZELICZ}"' in usun
    assert "hx-" not in usun
    dodaj = _znacznik(html, r"<button[^>]*value=\"dodaj:pozycje\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in dodaj
    assert "hx-" not in dodaj
    assert "Dodaj pozycję" in html


def test_enter_w_polu_ceny_nie_dodaje_ani_nie_usuwa_pozycji() -> None:
    # Przeglądarka wysyła Enter przez pierwszy przycisk formularza; wyłączony przycisk blokuje to
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(
            _pozycja(0, "Projekt strony", "1", "1 000,00"),
            _pozycja(1, "Opieka", "2", "250,00"),
        ),
        p=PRZELICZ,
    )
    pierwszy = _znacznik(html, r"<button[^>]*>")
    assert "disabled" in pierwszy
    assert "hidden" in pierwszy
    assert 'type="submit"' in pierwszy
    assert "usun:" not in pierwszy
    assert html.index(pierwszy) < html.index('value="usun:pozycje.0"')


def test_zmiana_ceny_odswieza_podsumowanie() -> None:
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(_pozycja(0, "Projekt strony", "1", "1 000,00")),
        p=PRZELICZ,
    )
    cena = _znacznik(html, r"<input[^>]*name=\"pozycje\.0\.cena\"[^>]*>")
    assert 'hx-target="#podsumowanie"' in cena
    assert 'hx-select="#podsumowanie"' in cena
    assert 'hx-swap="outerHTML"' in cena


def test_adres_przelicz_nie_zawiera_danych_faktury() -> None:
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(_pozycja(0, "Projekt strony", "1", "1 000,00")),
        p=PRZELICZ,
    )
    cena = _znacznik(html, r"<input[^>]*name=\"pozycje\.0\.cena\"[^>]*>")
    adres = re.search(r'hx-post="([^"]*)"', cena)
    assert adres is not None
    assert adres.group(1) == PRZELICZ
    assert "?" not in adres.group(1)


def test_sasiednie_pole_odswieza_tylko_podsumowanie() -> None:
    # Sąsiednie pole celuje w #podsumowanie, więc tekst wpisany w nie zostaje w formularzu
    html = _makro(
        "tabela_pol",
        "t, p",
        t=_tabela(_pozycja(0, "Projekt strony", "1", "1 000,00")),
        p=PRZELICZ,
    )
    nazwa = _znacznik(html, r"<input[^>]*name=\"pozycje\.0\.nazwa\"[^>]*>")
    cel = re.search(r'hx-target="([^"]*)"', nazwa)
    assert cel is None or cel.group(1) == "#podsumowanie"


def test_blad_tabeli_ma_slowo_blad() -> None:
    # Tabela bez wierszy nie istnieje w programie, więc błąd pokazuje się nad jednym wierszem, jak w formularzu
    tabela = TabelaPol(
        "pozycje",
        "Pozycje",
        (_pozycja(0, "Projekt strony", "1", "1 000,00"),),
        "Dodaj pozycję",
        blad="Dodaj co najmniej jedną pozycję.",
    )
    html = _makro("tabela_pol", "t, p", t=tabela, p=PRZELICZ)
    assert '<span class="slowo-tonu">Błąd:</span> Dodaj co najmniej jedną pozycję.' in html


def test_blad_tabeli_stoi_nad_wierszami() -> None:
    tabela = TabelaPol(
        "pozycje",
        "Pozycje",
        (_pozycja(0, "Projekt strony", "1", "1 000,00"),),
        "Dodaj pozycję",
        blad="Dodaj co najmniej jedną pozycję.",
    )
    html = _makro("tabela_pol", "t, p", t=tabela, p=PRZELICZ)
    assert 'role="alert"' in html
    assert "Dodaj co najmniej jedną pozycję." in html
    assert html.index("Dodaj co najmniej jedną pozycję.") < html.index("pozycje.0.nazwa")


def test_podsumowanie_pokazuje_sumy_bez_przeliczania() -> None:
    # Wartości z opisu: 1 × 1 000,00 + 2 × 250,00 = 1 500,00; 23 % to 345,00; razem 1 845,00
    html = _makro(
        "podsumowanie",
        "p",
        p=Podsumowanie(
            tytul="Razem",
            kwoty=(
                Para(etykieta="Netto", wartosc="1 500,00 zł"),
                Para(etykieta="VAT 23 %", wartosc="345,00 zł"),
                Para(etykieta="Do zapłaty", wartosc="1 845,00 zł"),
            ),
        ),
    )
    assert 'id="podsumowanie"' in html
    assert "1 500,00 zł" in html
    assert "345,00 zł" in html
    assert "1 845,00 zł" in html


def test_podsumowanie_pokazuje_zdanie_i_braki() -> None:
    html = _makro(
        "podsumowanie",
        "p",
        p=Podsumowanie(
            tytul="Razem",
            kwoty=(Para(etykieta="Do zapłaty", wartosc="0,00 zł"),),
            braki=(Brak(etykieta="Data sprzedaży", klucz="data_sprzedazy"),),
            zdanie="Brakuje daty sprzedaży.",
        ),
    )
    assert "Brakuje daty sprzedaży." in html
    assert "Data sprzedaży" in html
