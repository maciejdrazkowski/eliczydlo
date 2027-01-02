"""Rama strony: pole „Co się stało?”, działy, firma, Więcej, motyw i szablon bazowy bez skryptów."""

from __future__ import annotations

import re

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu, Rama


def _strona(rama: Rama) -> str:
    return zbuduj_srodowisko(lambda: "token-testowy").get_template("baza.html").render(rama=rama)


def _menu(html: str) -> str:
    dopasowanie = re.search(r'<nav id="menu".*?</nav>', html, re.S)
    assert dopasowanie is not None
    return dopasowanie.group(0)


def _pelna_rama() -> Rama:
    return Rama(
        firma="Firma Przykładowa",
        nip="1234563218",
        adres_firm="/firmy",
        okres="Listopad 2026",
        adres_okresow="/okres?miesiac=2026-11",
        poprzedni="/okres?miesiac=2026-10",
        nastepny="/okres?miesiac=2026-12",
        dzialy=(
            PozycjaMenu("Dziś", "/", ikona="dzis", aktywna=True),
            PozycjaMenu("Rozliczenie", "/rozliczenie", czeka="3", ikona="rozliczenie"),
            PozycjaMenu("Doradca", "/doradca", powod="Brak przepisów.", ikona="doradca"),
        ),
        w_dziale=(
            GrupaMenu("Więcej w dziale Rozliczenie", (PozycjaMenu("Bank", "/bank"),)),
            GrupaMenu("", (PozycjaMenu("VAT", "/vat"),)),
        ),
        wiecej=(GrupaMenu("Program", (PozycjaMenu("Ustawienia", "/ustawienia"),)),),
        motyw="ciemny",
        znajdz="/znajdz",
        tylko_odczyt="Tylko do odczytu.",
        alarm="Stary program dopisał zmiany.",
        srodowisko_testowe=True,
        # Odsyłacz Więcej jest tylko przy zalogowanej sesji, więc pełna rama jest ramą zalogowanego użytkownika
        zalogowana=True,
    )


def test_znajdz_daje_formularz_get_z_podpisem_bez_skryptu() -> None:
    html = _strona(Rama(znajdz="/znajdz"))
    formularz = html[html.index("<form") : html.index("</form>")]
    assert 'method="get" action="/znajdz"' in formularz
    assert '<label for="rama-szukaj">Co się stało?</label>' in formularz
    assert 'name="szukaj"' in formularz
    assert 'aria-keyshortcuts="Control+K"' in formularz
    assert 'type="submit"' in formularz
    assert "Znajdź" in formularz
    # Skrypty z adresem src są dozwolone, zakazany jest skrypt wpisany w HTML
    assert re.search(r"<script(?![^>]*\ssrc=)", html) is None


def test_pusta_rama_nie_pokazuje_firmy_miesiaca_ani_dzialow() -> None:
    pusta = _strona(Rama())
    assert 'class="rama-firma"' not in pusta
    assert 'class="rama-okres"' not in pusta
    assert "<li>" not in pusta
    assert "hidden" in _menu(pusta)
    assert '<main id="tresc"' in pusta


def test_pelna_rama_pokazuje_firme_miesiac_i_dzialy() -> None:
    pelna = _strona(_pelna_rama())
    assert "Firma Przykładowa" in pelna
    assert "Listopad 2026" in pelna
    assert "Rozliczenie" in _menu(pelna)
    assert "NIP 1234563218" in pelna


def test_brak_pustego_href_gdy_brakuje_adresu() -> None:
    bez_adresow = _strona(Rama(firma="Firma", okres="Listopad 2026", dzialy=(PozycjaMenu("Dziś", "/"),)))
    assert 'href=""' not in bez_adresow
    # Firma i miesiąc bez adresu są zwykłym tekstem
    assert '<span class="rama-firma">' in bez_adresow
    assert "<span>Listopad 2026</span>" in bez_adresow
    assert 'href=""' not in _strona(_pelna_rama())


def test_firma_i_wiecej_sa_zwyklymi_odsylaczami() -> None:
    html = _strona(_pelna_rama())
    assert '<a class="rama-firma" href="/firmy" data-okno>' in html
    assert '<a class="rama-wiecej" href="/wiecej" data-okno aria-label="Więcej">' in html
    # Bez skryptu odsyłacz prowadzi do strony, więc adres jest w atrybucie href
    assert 'href="/wiecej"' in html


def test_nazwa_firmy_ze_znakami_specjalnymi_wychodzi_jako_tekst() -> None:
    html = _strona(Rama(firma='<b>"Firma"</b> & <i>x</i>', adres_firm="/firmy"))
    assert "<b>" not in html
    assert "<i>x</i>" not in html
    assert "&lt;b&gt;" in html
    assert "&amp;" in html


def test_data_motyw_tylko_dla_jasnego_i_ciemnego() -> None:
    assert '<html lang="pl" data-motyw="jasny">' in _strona(Rama(motyw="jasny"))
    assert '<html lang="pl" data-motyw="ciemny">' in _strona(Rama(motyw="ciemny"))
    assert "data-motyw" not in _strona(Rama(motyw="systemowy"))
    assert "data-motyw" not in _strona(Rama())


def test_strona_nie_ma_stylu_ani_skryptu_wpisanego_w_html() -> None:
    html = _strona(_pelna_rama())
    assert re.search(r"\sstyle=", html) is None
    assert re.search(r"<script(?![^>]*\ssrc=)", html) is None


def test_odswiezenie_menu_daje_liczby() -> None:
    # Żądanie z hx-select-oob="#menu" dostaje ten sam element, więc liczba czekających spraw musi stać w nim
    menu = _menu(_strona(_pelna_rama()))
    assert menu.count('id="menu"') == 1
    assert '<span class="licznik">3</span>' in menu


def test_zwykle_odsylacze_dzialu_bez_licznika_przy_powodzie() -> None:
    menu = _menu(_strona(_pelna_rama()))
    assert '<a class="dzial" href="/rozliczenie">' in menu
    assert 'aria-current="page"' in menu
    # Zablokowany dział nie ma adresu i nie dostaje licznika
    assert '<span class="dzial" aria-disabled="true">' in menu
    assert 'href="/doradca"' not in menu


def test_menu_stoi_przed_tresca_i_sekcje_z_tytulem_sa_na_dole() -> None:
    html = _strona(_pelna_rama())
    assert html.index('id="menu"') < html.index('id="ekran"') < html.index('id="tresc"')
    # Sekcja bez tytułu stoi przed zwiniętymi, a te z tytułem na samym końcu treści
    assert html.index('href="/vat"') < html.index("<details")
    assert html.index('href="/bank"') < html.index("</main>")
    assert html.index("<details") < html.index("</main>")
    assert "<summary>Więcej w dziale Rozliczenie</summary>" in html


def test_zakres_wiecej_nie_jest_w_pasku_gornym() -> None:
    # Zakończ program i stan danych stoją na stronie Więcej, nie w ramie
    html = _strona(_pelna_rama())
    assert "rama-zakoncz" not in html
    assert "rama-stan" not in html
    assert "Ustawienia" not in html[: html.index('id="ekran"')]
