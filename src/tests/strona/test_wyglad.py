"""Straż wyglądu: każda reguła ma próbę, która daje naruszenie, a drzewo strony i wzornik nie mają naruszeń."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

import pytest
from jinja2 import UndefinedError

import eliczydlo.strona as strona
from eliczydlo.strona import wzornik
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Kolumna,
    Komorka,
    PasekDzialan,
    Pole,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajPola,
    StanWysylki,
    SladWidoku,
    Tabela,
    Wiersz,
)

STRONA = Path(strona.__file__).parent

_KOMENTARZ_JINJA = re.compile(r"\{#.*?#\}", re.S)
_WYRAZENIE_JINJA = re.compile(r"\{\{(.*?)\}\}|\{%(.*?)%\}", re.S)
_LITERAL = re.compile(r"\"[^\"]*\"|'[^']*'")
_ZNACZNIK_HTML = re.compile(r"<[a-zA-Z]")
_IMPORT_MAKR = re.compile(r'\{%-?\s*from\s+"skladniki\.html"\s+import\s+([^%]*?)\s*-?%\}')
_OPERATOR = re.compile(r"[+\-*/%]")
_HEX = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
_RGB = re.compile(r"\brgba?\(")
# Jedyny dozwolony cień to cień papieru; `box-shadow` z inną wartością liczy się jak cień zakazany
_BOX_SHADOW = re.compile(r"box-shadow\s*:([^;}]*)")
_CIEN_I_GRADIENT = re.compile(r"text-shadow\s*:|drop-shadow\(|gradient\(")
# Główny przycisk jest jednym elementem z klasą; opakowanie `pasek-glowna` się nie liczy
_PRZYCISK_GLOWNY = re.compile(r'<[a-zA-Z][^>]*?\sclass="(?:[^"]*\s)?(?:przycisk-glowny|przycisk-nieodwracalny)(?:\s[^"]*)?"')
_IMPORT_ZAKAZANY = re.compile(r"^\s*(?:import|from)\s+(?:decimal|sqlite3)\b", re.M)
_SUMA = re.compile(r"\bsum\(|\bDecimal\(")
# `forma` jako słowo albo początek identyfikatora (forma, forma_prawna, formy), bez `format` i `formatuj`
_FORMA = re.compile(r"(?<![^\W_])forma(?!t)|opodatk|rodzaj_ksi|ksi[eę]g", re.I)
_POROWNANIE = re.compile(r"==|!=|\bin\b|<|(?<!-)>")
_DZIALANIE_NA_KWOCIE = re.compile(
    r"(kwot|brutto|netto|vat|razem|suma)\w*\s*[-+*/]|[-+*/]\s*\w*(kwot|brutto|netto|vat|razem|suma)",
    re.I,
)


def _wyrazenia(tekst: str) -> list[str]:
    # Wnętrza `{{ }}` i `{% %}` bez komentarzy i bez tekstu w cudzysłowach, ograniczniki z kreską też znikają
    bez_komentarzy = _KOMENTARZ_JINJA.sub("", tekst)
    wynik: list[str] = []
    for dopasowanie in _WYRAZENIE_JINJA.finditer(bez_komentarzy):
        wnetrze = dopasowanie.group(1) or dopasowanie.group(2) or ""
        wynik.append(_LITERAL.sub('""', wnetrze).strip("- \t\n"))
    return wynik


def _ekran(tekst: str) -> bool:
    return re.search(r'\{%-?\s*extends\s+"baza\.html"\s*-?%\}', tekst) is not None


def naruszenia_szablonu(nazwa: str, tekst: str) -> list[str]:
    naruszenia: list[str] = []
    if _ekran(tekst):
        bez_jinja = _WYRAZENIE_JINJA.sub("", _KOMENTARZ_JINJA.sub("", tekst))
        if re.search(r"\bclass\s*=", bez_jinja):
            naruszenia.append(f"{nazwa}: class= w szablonie ekranu")
        if re.search(r"\bstyle\s*=", bez_jinja):
            naruszenia.append(f"{nazwa}: style= w szablonie ekranu")
        if _ZNACZNIK_HTML.search(bez_jinja):
            naruszenia.append(f"{nazwa}: własny znacznik HTML w szablonie ekranu")
    for importowane in _IMPORT_MAKR.finditer(tekst):
        if not importowane.group(1).strip().endswith("with context"):
            naruszenia.append(f"{nazwa}: import makr bez with context")
    if any(_OPERATOR.search(_LITERAL.sub('""', wyrazenie)) for wyrazenie in _wyrazenia(tekst)):
        naruszenia.append(f"{nazwa}: arytmetyka w szablonie")
    if _SUMA.search(tekst):
        naruszenia.append(f"{nazwa}: sum() albo Decimal() w szablonie")
    for wyrazenie in _wyrazenia(tekst):
        bez_tekstu = _LITERAL.sub('""', wyrazenie)
        if _FORMA.search(bez_tekstu) and _POROWNANIE.search(bez_tekstu):
            naruszenia.append(f"{nazwa}: porównanie formy, opodatkowania albo rodzaju księgi w szablonie")
    return naruszenia


def naruszenia_arkusza(nazwa: str, tekst: str) -> list[str]:
    naruszenia: list[str] = []
    if nazwa != "zmienne.css":
        if _HEX.search(tekst):
            naruszenia.append(f"{nazwa}: kolor szesnastkowy poza zmienne.css")
        if _RGB.search(tekst):
            naruszenia.append(f"{nazwa}: kolor rgb() albo rgba() poza zmienne.css")
    cienie_obce = any(wartosc.strip() != "var(--cien-papieru)" for wartosc in _BOX_SHADOW.findall(tekst))
    if cienie_obce or _CIEN_I_GRADIENT.search(tekst):
        naruszenia.append(f"{nazwa}: cień albo gradient w arkuszu")
    return naruszenia


def naruszenia_python(nazwa: str, tekst: str) -> list[str]:
    naruszenia: list[str] = []
    for nr, linia in enumerate(tekst.splitlines(), 1):
        if _IMPORT_ZAKAZANY.search(linia):
            naruszenia.append(f"{nazwa}:{nr}: strona nie importuje decimal ani sqlite3")
    if "ekrany" not in Path(nazwa).parts:
        return naruszenia
    for nr, linia in enumerate(tekst.splitlines(), 1):
        if _SUMA.search(linia):
            naruszenia.append(f"{nazwa}:{nr}: sum() albo Decimal() w ekranie")
        if _FORMA.search(linia) and _POROWNANIE.search(linia):
            naruszenia.append(f"{nazwa}:{nr}: porównanie formy, opodatkowania albo rodzaju księgi w ekranie")
        if _DZIALANIE_NA_KWOCIE.search(linia):
            naruszenia.append(f"{nazwa}:{nr}: działanie na kwocie w ekranie")
    return naruszenia


def naruszenia_strony(html: str) -> list[str]:
    naruszenia: list[str] = []
    glowne = len(_PRZYCISK_GLOWNY.findall(html))
    if glowne > 1:
        naruszenia.append(f"{glowne} przyciski główne na ekranie, najwyżej jeden")
    if html.count('class="kwota-glowna"') > 1:
        naruszenia.append("więcej niż jedna kwota_glowna na ekranie")
    for blok in re.findall(r'<form id="[^"]*" class="warianty".*?</form>', html, re.S):
        if 'class="zastrzezenie"' not in blok:
            naruszenia.append("warianty bez zastrzeżenia")
    return naruszenia


def naruszenia_drzewa(katalog: Path) -> list[str]:
    naruszenia: list[str] = []
    for plik in sorted((katalog / "szablony").rglob("*.html")):
        naruszenia += naruszenia_szablonu(str(plik.relative_to(katalog)), plik.read_text(encoding="utf-8"))
    for plik in sorted((katalog / "statyczne").glob("*.css")):
        naruszenia += naruszenia_arkusza(plik.name, plik.read_text(encoding="utf-8"))
    for plik in sorted(katalog.rglob("*.py")):
        naruszenia += naruszenia_python(str(plik.relative_to(katalog)), plik.read_text(encoding="utf-8"))
    return naruszenia


def _html(szablon: str, **kontekst: object) -> str:
    srodowisko = zbuduj_srodowisko(lambda: "token-testowy")
    return srodowisko.from_string(szablon).render(rama=Rama(), **kontekst)


def test_drzewo_strony_nie_ma_naruszen() -> None:
    assert naruszenia_drzewa(STRONA) == []


def test_strony_wzornika_nie_maja_naruszen_w_html() -> None:
    srodowisko = zbuduj_srodowisko(lambda: "token-testowy")
    for nazwa, szablon, dane in wzornik.strony():
        html = srodowisko.get_template(szablon).render(rama=dane.rama, e=dane)
        assert naruszenia_strony(html) == [], nazwa


def test_zapisz_rysuje_wszystkie_strony_do_plikow(tmp_path: Path) -> None:
    pliki = wzornik.zapisz(tmp_path)
    assert len(pliki) == len(wzornik.strony())
    assert all("<!doctype html>" in plik.read_text(encoding="utf-8") for plik in pliki)


def test_kazde_makro_ma_strony() -> None:
    makra = set(re.findall(r"\{% macro (\w+)", (STRONA / "szablony" / "skladniki.html").read_text(encoding="utf-8")))
    publiczne = {makro for makro in makra if not makro.startswith("_")}
    pokryte = {dane.makro for _, _, dane in wzornik.strony() if isinstance(dane, wzornik.Wzorzec)}
    assert publiczne <= pokryte


def test_nieznane_makro_wzornika_przerywa_rysowanie() -> None:
    # Makro bez gałęzi nie może dać pustej strony, więc szablon się przerywa
    szablon = zbuduj_srodowisko(lambda: "token-testowy").get_template("wzornik/makro.html")
    e = wzornik.Wzorzec(makro="nieistniejace", argumenty=())
    with pytest.raises(UndefinedError):
        szablon.render(rama=e.rama, e=e)


def test_komorka_z_plikiem_ma_pobranie_a_zwykly_adres_nie() -> None:
    wiersz = Wiersz(
        id="1",
        adres="/faktury/1",
        komorki=(Komorka(tekst="FV/1"), Komorka(tekst="faktura.pdf", adres="/pliki/k-123")),
    )
    tabela = Tabela(
        id="t",
        podpis="Faktury",
        kolumny=(Kolumna(klucz="numer", naglowek="Numer"), Kolumna(klucz="plik", naglowek="Plik")),
        wiersze=(wiersz,),
        pusto=Pusto(zdanie="Brak faktur."),
    )
    html = _html('{% from "skladniki.html" import tabela with context %}{{ tabela(t) }}', t=tabela)
    assert 'href="/pliki/k-123" data-pobranie>faktura.pdf</a>' in html
    assert 'href="/faktury/1">FV/1</a>' in html
    assert html.count("data-pobranie") == 1


def test_kazdy_rodzaj_pola_czynnosci_i_stanu_wysylki_ma_stan() -> None:
    wzorce = [dane for _, _, dane in wzornik.strony() if isinstance(dane, wzornik.Wzorzec)]
    pola = [dane.argumenty[0] for dane in wzorce if dane.makro == "pole"]
    assert {pole.rodzaj for pole in pola if isinstance(pole, Pole)} == set(RodzajPola)
    czynnosci = [
        czynnosc
        for dane in wzorce
        if dane.makro == "czynnosci"
        for czynnosc in cast(tuple[Czynnosc, ...], dane.argumenty[0])
    ]
    assert {czynnosc.rodzaj for czynnosc in czynnosci} == set(RodzajCzynnosci)
    wyniki = {
        dane.wynik.stan for _, _, dane in wzornik.strony() if isinstance(dane, wzornik.EkranWynik)
    }
    assert wyniki == set(StanWysylki)


# Próby: każda reguła straży ma przypadek, który daje naruszenie


def test_proba_szablon_z_klasa_wlasna_nie_przechodzi() -> None:
    tekst = '{% extends "baza.html" %}{% block tresc %}<div class="moja">x</div>{% endblock %}'
    naruszenia = naruszenia_szablonu("probny.html", tekst)
    assert any("class=" in n for n in naruszenia)
    assert any("znacznik HTML" in n for n in naruszenia)


def test_proba_style_w_szablonie_ekranu_nie_przechodzi() -> None:
    tekst = '{% extends "baza.html" %}{% block tresc %}<p style="color: red">x</p>{% endblock %}'
    assert any("style=" in n for n in naruszenia_szablonu("probny.html", tekst))


def test_proba_import_makra_bez_with_context_nie_przechodzi() -> None:
    tekst = '{% from "skladniki.html" import naglowek %}{{ naglowek("a", "b") }}'
    assert naruszenia_szablonu("probny.html", tekst) == [
        "probny.html: import makr bez with context"
    ]


def test_proba_kolor_szesnastkowy_poza_zmiennymi_nie_przechodzi() -> None:
    tekst = ".przycisk { color: #1B1F24; }"
    assert naruszenia_arkusza("skladniki.css", tekst) == [
        "skladniki.css: kolor szesnastkowy poza zmienne.css"
    ]


def test_proba_kolor_w_zmiennych_przechodzi() -> None:
    assert naruszenia_arkusza("zmienne.css", ":root { --tlo: #FFFFFF; }") == []


def test_proba_box_shadow_nie_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".kafel { box-shadow: 0 1px 2px red; }") == [
        "uklad.css: cień albo gradient w arkuszu"
    ]


def test_proba_gradient_nie_przechodzi() -> None:
    tekst = ".pasek { background: linear-gradient(red, blue); }"
    assert naruszenia_arkusza("uklad.css", tekst) == ["uklad.css: cień albo gradient w arkuszu"]


def test_proba_rgb_poza_zmiennymi_nie_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".pasek { color: rgb(0, 0, 0); }") == [
        "uklad.css: kolor rgb() albo rgba() poza zmienne.css"
    ]


def test_proba_rgba_poza_zmiennymi_nie_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".pasek { background: rgba(0, 0, 0, 0.5); }") == [
        "uklad.css: kolor rgb() albo rgba() poza zmienne.css"
    ]


def test_proba_rgba_w_zmiennych_przechodzi() -> None:
    assert naruszenia_arkusza("zmienne.css", ":root { --cien-mocny: rgba(0, 0, 0, 0.2); }") == []


def test_proba_cien_papieru_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".kartka { box-shadow: var(--cien-papieru); }") == []


def test_proba_cien_inny_niz_papieru_nie_przechodzi() -> None:
    tekst = ".kafel { box-shadow: var(--cien-papieru), 0 0 0 1px var(--linia); }"
    assert naruszenia_arkusza("uklad.css", tekst) == ["uklad.css: cień albo gradient w arkuszu"]


def test_proba_cien_z_wlasna_wartoscia_nie_przechodzi() -> None:
    tekst = ".kafel { box-shadow: 0 0 0 1px var(--linia); }"
    assert naruszenia_arkusza("uklad.css", tekst) == ["uklad.css: cień albo gradient w arkuszu"]


def test_proba_text_shadow_nie_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".tytul { text-shadow: 0 1px var(--linia); }") == [
        "uklad.css: cień albo gradient w arkuszu"
    ]


def test_proba_drop_shadow_nie_przechodzi() -> None:
    assert naruszenia_arkusza("uklad.css", ".ikona { filter: drop-shadow(0 1px var(--linia)); }") == [
        "uklad.css: cień albo gradient w arkuszu"
    ]


def test_proba_glowny_w_naglowku_i_formularzu_nie_przechodzi() -> None:
    html = (
        '<header class="naglowek"><a class="przycisk przycisk-glowny" href="/x">Dodaj</a></header>'
        '<form class="formularz"><button type="submit" class="przycisk przycisk-glowny">Zapisz</button></form>'
    )
    assert naruszenia_strony(html) == ["2 przyciski główne na ekranie, najwyżej jeden"]


def test_proba_nieodwracalny_obok_glownego_w_naglowku_nie_przechodzi() -> None:
    html = (
        '<header class="naglowek"><a class="przycisk przycisk-glowny" href="/x">Dodaj</a></header>'
        '<button type="submit" class="przycisk przycisk-nieodwracalny przycisk-glowny">Usuń</button>'
    )
    assert naruszenia_strony(html) == ["2 przyciski główne na ekranie, najwyżej jeden"]


def test_proba_jeden_przycisk_glowny_z_opakowaniem_przechodzi() -> None:
    html = (
        '<div class="pasek-glowna"><button type="submit" class="przycisk przycisk-glowny">Zapisz</button></div>'
    )
    assert naruszenia_strony(html) == []


def test_proba_dwa_przyciski_glowne_nie_przechodza() -> None:
    pasek = PasekDzialan(glowna=Czynnosc("Zapisz", "/zapisz", RodzajCzynnosci.ODSYLACZ), zdanie="x")
    html = _html(
        '{% from "skladniki.html" import pasek with context %}{{ pasek(p) }}{{ pasek(p) }}',
        p=pasek,
    )
    naruszenia = naruszenia_strony(html)
    assert len(naruszenia) == 1
    assert "przyciski główne" in naruszenia[0]


def test_proba_dwie_kwoty_glowne_nie_przechodza() -> None:
    kwota = SladWidoku(klucz="razem", nazwa="Razem", wartosc="1 845,00 zł")
    html = _html(
        '{% from "skladniki.html" import kwota_glowna with context %}'
        "{{ kwota_glowna(k, \"\") }}{{ kwota_glowna(k, \"\") }}",
        k=kwota,
    )
    assert naruszenia_strony(html) == ["więcej niż jedna kwota_glowna na ekranie"]


def test_proba_warianty_bez_zastrzezenia_nie_przechodza() -> None:
    html = '<form id="w" class="warianty"><fieldset><legend>Pytanie</legend></fieldset></form>'
    assert naruszenia_strony(html) == ["warianty bez zastrzeżenia"]


def test_proba_decimal_w_strona_nie_przechodzi() -> None:
    assert naruszenia_python("strona/przyklad.py", "from decimal import Decimal\n") == [
        "strona/przyklad.py:1: strona nie importuje decimal ani sqlite3"
    ]


def test_proba_sqlite3_w_strona_nie_przechodzi() -> None:
    assert naruszenia_python("strona/przyklad.py", "import sqlite3\n") == [
        "strona/przyklad.py:1: strona nie importuje decimal ani sqlite3"
    ]


def test_proba_arytmetyki_w_szablonie_nie_przechodzi() -> None:
    naruszenia = naruszenia_szablonu("probny.html", "{{ kwota + vat }}")
    assert naruszenia == ["probny.html: arytmetyka w szablonie"]


def test_proba_jinja_z_napisem_z_minusem_przechodzi() -> None:
    assert naruszenia_szablonu("probny.html", '{{ ikona("w-lewo", "Poprzedni") }}') == []


def test_proba_sum_w_szablonie_nie_przechodzi() -> None:
    assert naruszenia_szablonu("probny.html", "{{ sum(kwoty) }}") == [
        "probny.html: sum() albo Decimal() w szablonie"
    ]


def test_proba_porownania_formy_w_szablonie_nie_przechodzi() -> None:
    tekst = '{% if e.forma_prawna == "spolka" %}x{% endif %}'
    assert naruszenia_szablonu("probny.html", tekst) == [
        "probny.html: porównanie formy, opodatkowania albo rodzaju księgi w szablonie"
    ]


def test_proba_format_w_szablonie_przechodzi() -> None:
    tekst = '{% if p.wartosc[5:7] == "%02d"|format(loop.index) %}x{% endif %}'
    assert naruszenia_szablonu("probny.html", tekst) == []


def test_proba_porownanie_pola_forma_prawna_w_szablonie_nie_przechodzi() -> None:
    tekst = '{% if firma.forma_prawna == "JDG" %}x{% endif %}'
    assert naruszenia_szablonu("probny.html", tekst) == [
        "probny.html: porównanie formy, opodatkowania albo rodzaju księgi w szablonie"
    ]


def test_proba_plik_ekranu_z_porownaniem_formy_daje_jedno_naruszenie() -> None:
    tekst = (
        "def widok(firma: Firma) -> str:\n"
        '    if firma.forma_prawna == "spolka":\n'
        '        return "a"\n'
        '    return "b"\n'
    )
    naruszenia = naruszenia_python("strona/ekrany/zepsuty.py", tekst)
    assert len(naruszenia) == 1
    assert naruszenia[0].startswith("strona/ekrany/zepsuty.py:2:")


def test_proba_sum_w_ekranie_nie_przechodzi() -> None:
    naruszenia = naruszenia_python("strona/ekrany/przyklad.py", "razem = sum(kwoty)\n")
    assert naruszenia == ["strona/ekrany/przyklad.py:1: sum() albo Decimal() w ekranie"]


def test_proba_dzialania_na_kwocie_w_ekranie_nie_przechodzi() -> None:
    naruszenia = naruszenia_python("strona/ekrany/przyklad.py", "do_zaplaty = netto + vat\n")
    assert naruszenia == ["strona/ekrany/przyklad.py:1: działanie na kwocie w ekranie"]

