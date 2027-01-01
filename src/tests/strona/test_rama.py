"""Rama strony: pole „Co się stało?”, pusta rama i szablon bazowy bez skryptów."""

from __future__ import annotations

import re

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu, Rama


def _strona(rama: Rama) -> str:
    return zbuduj_srodowisko(lambda: "token-testowy").get_template("baza.html").render(rama=rama)


def test_znajdz_daje_formularz_get_z_podpisem_bez_skryptu() -> None:
    html = _strona(Rama(znajdz="/znajdz"))
    formularz = html[html.index("<form") : html.index("</form>")]
    assert 'method="get" action="/znajdz"' in formularz
    assert '<label for="rama-szukaj">Co się stało?</label>' in formularz
    assert 'name="szukaj"' in formularz
    assert 'aria-keyshortcuts="Control+K"' in formularz
    assert 'type="submit"' in formularz
    # Skrypty z adresem src są dozwolone, zakazany jest skrypt wpisany w HTML
    assert re.search(r"<script(?![^>]*\ssrc=)", html) is None


def test_pusta_rama_nie_pokazuje_firmy_okresu_ani_menu() -> None:
    pelna = _strona(
        Rama(
            firma="Firma Przykładowa",
            adres_firm="/firma",
            okres="Listopad 2026",
            adres_okresow="/okres",
            menu=(GrupaMenu("Praca", (PozycjaMenu("Sprzedaż", "/sprzedaz"),)),),
        )
    )
    assert "Firma Przykładowa" in pelna
    assert "Listopad 2026" in pelna
    assert "Sprzedaż" in pelna

    pusta = _strona(Rama())
    assert 'class="rama-firma"' not in pusta
    assert 'class="rama-okres"' not in pusta
    assert 'class="menu-grupa"' not in pusta
    assert "<li>" not in pusta
    assert '<main id="tresc"' in pusta
