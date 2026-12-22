"""Pliki statyczne i szablony pod CSP `default-src 'self'` (bez inline)."""

from __future__ import annotations

import hashlib
import re

import pytest

from eliczydlo.web import strony
from eliczydlo.web.strony import KATALOG_STATYKOW, KATALOG_SZABLONOW

SHA256_HTMX = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"


def test_htmx_to_zweryfikowane_2_0_11():
    tresc = (KATALOG_STATYKOW / "htmx.min.js").read_bytes()
    assert len(tresc) == 52182
    assert hashlib.sha256(tresc).hexdigest() == SHA256_HTMX
    readme = (KATALOG_STATYKOW / "README.md").read_bytes().decode("utf-8")
    assert SHA256_HTMX in readme and "2.0.11" in readme


def test_konfiguracja_htmx_w_layoucie():
    baza = (KATALOG_SZABLONOW / "baza.html").read_bytes().decode("utf-8")
    meta = re.search(r'<meta name="htmx-config" content=\'([^\']*)\'>', baza)
    assert meta, "layout bez <meta name=htmx-config>"
    assert '"includeIndicatorStyles":false' in meta.group(1)
    assert '"allowEval":false' in meta.group(1)
    assert "<script src=\"{{ statyka('htmx.min.js') }}\"" in baza


def test_szablony_bez_skryptow_i_stylow_inline():
    for plik in sorted(KATALOG_SZABLONOW.rglob("*.html")):
        tekst = plik.read_bytes().decode("utf-8")
        for skrypt in re.findall(r"<script\b[^>]*>", tekst):
            assert "src=\"{{ statyka('" in skrypt, (plik.name, skrypt)
        assert not re.search(r"<script\b[^>]*>\s*[^<\s]", tekst), plik.name
        assert "<style" not in tekst, plik.name
        assert not re.search(r"\sstyle\s*=", tekst), plik.name
        assert not re.search(r"\son[a-z]+\s*=", tekst), plik.name


def test_pliki_tekstowe_strony_bez_crlf():
    for katalog in (KATALOG_STATYKOW, KATALOG_SZABLONOW):
        for plik in katalog.rglob("*"):
            if plik.is_file() and plik.suffix in {".html", ".js", ".css", ".md"}:
                assert b"\r" not in plik.read_bytes(), plik.name


def test_kazdy_ekran_ma_ikone_z_arkusza():
    """ wyglądu: ikona przy każdej pozycji menu i w dolnym pasku
    pochodzi z lokalnego arkusza `static/ikony.svg` (CSP: bez CDN)."""
    from eliczydlo.web import ekrany_gui, uklad

    arkusz = (KATALOG_STATYKOW / "ikony.svg").read_bytes().decode("utf-8")
    symbole = set(re.findall(r'<symbol id="([a-z0-9-]+)"', arkusz))
    assert "License" in arkusz
    assert {e.klucz for e in ekrany_gui.EKRANY} <= set(uklad.IKONY_EKRANOW)
    uzyte = set(uklad.IKONY_EKRANOW.values()) | {uklad.IKONA_DOMYSLNA}
    for szablon in sorted(KATALOG_SZABLONOW.rglob("*.html")):
        uzyte |= set(re.findall(r"statyka\('ikony\.svg'\) \}\}#([a-z0-9-]+)\"", szablon.read_bytes().decode("utf-8")))
    assert uzyte <= symbole, uzyte - symbole


def test_data_auto_wysyla_tylko_po_wyborze_z_listy_przelaczniku_i_polu_wyboru():
    """Pola tekstowe i daty wysyła Enter, nie zdarzenie `change` w trakcie
    pisania (JS jest dodatkiem, więc test sprawdza kod, nie przeglądarkę)."""
    js = (KATALOG_STATYKOW / "ui.js").read_bytes().decode("utf-8")
    funkcja = re.search(r"function wysylaPrzyZmianie\(pole\) \{(.*?)\n  \}", js, re.S)
    assert funkcja, "brak funkcji wysylaPrzyZmianie w ui.js"
    cialo = funkcja.group(1)
    assert '"SELECT"' in cialo and '"radio"' in cialo and '"checkbox"' in cialo
    assert not re.search(r'"(text|date|search|number)"', cialo)
    zmiana = re.search(r'addEventListener\("change", function \(e\) \{\s*var pole = e\.target;\s*var formularz', js)
    assert zmiana and "wysylaPrzyZmianie(pole)" in js[zmiana.start() :]
    baza = (KATALOG_SZABLONOW / "baza.html").read_bytes().decode("utf-8")
    assert "src=\"{{ statyka('ui.js') }}\"" in baza


def test_statyka_adres_ma_skrot_tresci_i_zmienia_sie_z_trescia(tmp_path):
    (tmp_path / "ekrany").mkdir()
    plik = tmp_path / "ekrany" / "a.css"
    plik.write_bytes(b"body { color: red; }\n")
    strony._skrot_pliku.cache_clear()
    pierwszy = strony.statyka("ekrany/a.css", katalog=tmp_path)
    oczekiwany = hashlib.sha256(b"body { color: red; }\n").hexdigest()[:10]
    assert pierwszy == f"/static/ekrany/a.css?v={oczekiwany}"
    # Skrót liczony raz na plik: zmiana treści bez czyszczenia cache nie zmienia adresu...
    plik.write_bytes(b"body { color: blue; }\n")
    assert strony.statyka("ekrany/a.css", katalog=tmp_path) == pierwszy
    # ...a po nowym starcie procesu (czysty cache) adres jest inny.
    strony._skrot_pliku.cache_clear()
    drugi = strony.statyka("ekrany/a.css", katalog=tmp_path)
    assert drugi != pierwszy and re.fullmatch(r"/static/ekrany/a\.css\?v=[0-9a-f]{10}", drugi)
    # Inny plik o innej treści ma inny skrót, ten sam plik w tym samym stanie — ten sam.
    (tmp_path / "b.css").write_bytes(b"x")
    assert strony.statyka("b.css", katalog=tmp_path) != strony.statyka("ekrany/a.css", katalog=tmp_path)
    assert strony.statyka("b.css", katalog=tmp_path) == strony.statyka("b.css", katalog=tmp_path)
    strony._skrot_pliku.cache_clear()


def test_statyka_prawdziwy_plik_to_skrot_z_katalogu_statykow():
    adres = strony.statyka("styl.css")
    oczekiwany = hashlib.sha256((KATALOG_STATYKOW / "styl.css").read_bytes()).hexdigest()[:10]
    assert adres == f"/static/styl.css?v={oczekiwany}"


def test_statyka_jest_globalem_jinja_i_fragment_ikony_idzie_po_zapytaniu():
    szablon = strony.SZABLONY.env.from_string("<use href=\"{{ statyka('ikony.svg') }}#plus\"/>")
    wynik = szablon.render()
    assert re.fullmatch(r'<use href="/static/ikony\.svg\?v=[0-9a-f]{10}#plus"/>', wynik), wynik


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pytest.mark.parametrize(
    "adres", ["/", "/skrzynka", "/dokumenty", "/zamkniecie", "/bank", "/podatki", "/ksiega", "/historia"]
)
def test_kazde_odwolanie_do_statyki_w_stronie_ma_skrot(klient, csrf_sesji, forma_prawna, adres):
    odp = klient.get(adres)
    if odp.status_code == 404:
        pytest.skip(f"ekran {adres} nie istnieje w torze {forma_prawna}")
    assert odp.status_code == 200
    odwolania = re.findall(r'(?:href|src)="(/static/[^"]*)"', odp.text)
    assert odwolania, adres
    for odwolanie in odwolania:
        assert re.fullmatch(r"/static/[a-z_./]+\?v=[0-9a-f]{10}(#[a-z0-9-]+)?", odwolanie), odwolanie
    assert any(o.startswith("/static/ikony.svg?v=") and "#" in o for o in odwolania), adres
    assert any(o.startswith("/static/styl.css?v=") for o in odwolania)
    if adres != "/":  # pulpit nie ma arkusza ekranu
        assert any(o.startswith("/static/ekrany/") for o in odwolania)
    # Plik pod adresem ze skrótem jest serwowany (zapytanie nie zmienia ścieżki).
    for odwolanie in odwolania:
        assert klient.get(odwolanie.split("#")[0]).status_code == 200, odwolanie


def test_strona_logowania_tez_ma_skrot_statyki(klient):
    odp = klient.get("/logowanie")
    assert odp.status_code == 200
    odwolania = re.findall(r'(?:href|src)="(/static/[^"]*)"', odp.text)
    assert odwolania and all("?v=" in o for o in odwolania), odwolania
