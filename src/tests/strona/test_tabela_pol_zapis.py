"""Tabela pól w formularzu bez podsumowania: przyciski idą na przelicz, nie na zapis, a puste pole miesiąca nie wybiera miesiąca."""

from __future__ import annotations

import re

import pytest

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Formularz,
    Pole,
    Rama,
    RodzajCzynnosci,
    RodzajPola,
    Szerokosc,
    TabelaPol,
    WierszPol,
)

PRZELICZ = "/op/faktury/wystaw/formularz"
ZAPIS = "/op/faktury/wystaw"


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


def _formularz(przelicz: str = PRZELICZ) -> Formularz:
    tabela = TabelaPol(
        "pozycje",
        "Pozycje",
        (_pozycja(0, "Projekt strony", "1", "1 000,00"), _pozycja(1, "Opieka", "2", "250,00")),
        "Dodaj pozycję",
    )
    zapis = Czynnosc(etykieta="Zapisz", adres=ZAPIS, rodzaj=RodzajCzynnosci.ZAPIS, id_polecenia="1", formularz="faktura")
    return Formularz(id="faktura", zapis=zapis, czesci=(tabela,), przelicz=przelicz)


def _znacznik(html: str, pattern: str) -> str:
    dopasowanie = re.search(pattern, html)
    assert dopasowanie is not None
    return dopasowanie.group(0)


def test_przyciski_tabeli_bez_podsumowania_id_na_przelicz_nie_na_zapis() -> None:
    html = _makro("formularz", "f, podsumowanie=false", f=_formularz())
    usun = _znacznik(html, r"<button[^>]*value=\"usun:pozycje\.0\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in usun
    dodaj = _znacznik(html, r"<button[^>]*value=\"dodaj:pozycje\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in dodaj
    assert f'formaction="{ZAPIS}"' not in html
    assert 'formaction=""' not in html


def test_pola_tabeli_bez_podsumowania_nie_wysylaja_zmiany() -> None:
    html = _makro("formularz", "f, podsumowanie=false", f=_formularz())
    cena = _znacznik(html, r"<input[^>]*name=\"pozycje\.0\.cena\"[^>]*>")
    assert "hx-post" not in cena


def test_pola_tabeli_z_podsumowaniem_wysylaja_przeliczenie() -> None:
    html = _makro("formularz", "f, podsumowanie=true", f=_formularz())
    cena = _znacznik(html, r"<input[^>]*name=\"pozycje\.0\.cena\"[^>]*>")
    assert f'hx-post="{PRZELICZ}"' in cena
    usun = _znacznik(html, r"<button[^>]*value=\"usun:pozycje\.0\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in usun


def test_formularz_z_tabela_bez_przelicz_daje_value_error() -> None:
    with pytest.raises(ValueError, match="przelicz"):
        _formularz(przelicz="")


def _miesiac(wartosc: str) -> Pole:
    return Pole("data_zapisu", "Miesiąc", RodzajPola.MIESIAC, wartosc, szerokosc=Szerokosc.M)


def test_puste_pole_miesiaca_nie_ma_wybranego_miesiaca() -> None:
    html = _makro("pole", "p", p=_miesiac(""))
    assert not re.search(r"<option value=\"\d\d\"[^>]* selected", html)
    assert re.search(r"<option value=\"\"\s+selected>", html)


def test_wybrany_miesiac_jest_zaznaczony_a_pusta_opcja_nie() -> None:
    html = _makro("pole", "p", p=_miesiac("2026-03"))
    assert '<option value="03" selected>' in html
    assert '<option value="" selected>' not in html


def test_tabela_bez_wymiany_trzyma_przyciski_na_przelicz_i_wyroznia_brak() -> None:
    # Bez podsumowania pola nie wysyłają zmiany, ale Usuń i Dodaj dalej idą na przelicz,
    # a brakujące pole z tabeli dostaje wyróżnienie, bo ono nie zależy od wysyłki
    tabela = TabelaPol(
        "pozycje",
        "Pozycje",
        (_pozycja(0, "", "1", "1 000,00"), _pozycja(1, "Opieka", "2", "250,00")),
        "Dodaj pozycję",
    )
    html = _makro("tabela_pol", "t, przelicz, bez_wymiany=true, brakujace=('pozycje.0.nazwa',)", t=tabela, przelicz=PRZELICZ)
    usun = _znacznik(html, r"<button[^>]*value=\"usun:pozycje\.0\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in usun
    dodaj = _znacznik(html, r"<button[^>]*value=\"dodaj:pozycje\"[^>]*>")
    assert f'formaction="{PRZELICZ}"' in dodaj
    assert "hx-post" not in html
    assert html.count("pole-brak") == 1
    assert 'class="pole pole-tekst szer-l pole-brak"' in html
    assert html.count("Brakuje") == 1
