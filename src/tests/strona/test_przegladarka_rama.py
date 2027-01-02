"""Rama strony w Chromium: szerokości, dolny pasek, okno, motyw, CSP, liczby w menu, cele dotyku i zrzuty wzornika.

Biegną w prawdziwym Chromium wskazanym zmienną `CHROMIUM`. Bez niej pomijają się z powodem,
więc bieg bez przeglądarki tych punktów nie dowodzi. Strony składają się z makr `skladniki.html`
i idą przez lokalny serwer `Serwer`. Nic tu nie zależy od zegara ściennego.

Zrzuty wzornika trafiają do katalogu z zmiennej `ZRZUTY_WZORNIKA`, a bez niej do katalogu tymczasowego testu.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import eliczydlo.strona as strona
from eliczydlo.strona import wzornik
from eliczydlo.strona.aplikacja import CSP
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Formularz,
    Komorka,
    Kolumna,
    Para,
    Pole,
    PasekDzialan,
    Podsumowanie,
    PozycjaMenu,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajKolumny,
    RodzajPola,
    Sekcja,
    Tabela,
    Wiersz,
)
from tests.strona.przegladarka import Przegladarka, Serwer, czekaj

STATYCZNE = Path(strona.__file__).parent / "statyczne"
CHROMIUM = os.environ.get("CHROMIUM", "")

pytestmark = pytest.mark.skipif(
    not CHROMIUM or not Path(CHROMIUM).exists(),
    reason="brak Chromium w zmiennej CHROMIUM; te punkty biegną w jobie z przeglądarką",
)

_HTML = (("Content-Type", "text/html; charset=utf-8"),)

# Pięć działów jak na pasku programu; sprawy czekające dają licznik na dziale
def _dzialy(czeka: str) -> tuple[PozycjaMenu, ...]:
    return (
        PozycjaMenu(etykieta="Dziś", adres="/", aktywna=True, ikona="dzis"),
        PozycjaMenu(etykieta="Sprzedaż", adres="/sprzedaz", ikona="sprzedaz"),
        PozycjaMenu(etykieta="Zakupy", adres="/zakupy", czeka=czeka, ikona="zakupy"),
        PozycjaMenu(etykieta="Rozliczenie", adres="/rozliczenie", ikona="rozliczenie"),
        PozycjaMenu(etykieta="Doradca", adres="/doradca", ikona="doradca"),
    )


RAMA = Rama(
    firma="Firma testowa",
    adres_firm="/firmy",
    okres="Styczeń 2027",
    adres_okresow="/okres?miesiac=2027-01",
    znajdz="/znajdz",
    dzialy=_dzialy("2"),
    # Odsyłacz Więcej rysuje się tylko przy pełnej sesji, więc strona testowa ma ją zalogowaną
    zalogowana=True,
)

# Każde naruszenie CSP, które przeglądarka odrzuciła, trafia do listy na stronie
REJESTR_CSP = (
    "window.__naruszenia = []; document.addEventListener('securitypolicyviolation', "
    "(e) => window.__naruszenia.push(e.violatedDirective));"
)

# Po fokusie pola albo przycisku paska zbiera elementy, które stoją pod dolnym paskiem albo menu
ZASLONIETE_PRZEZ_DOLNE_PASKI = """(() => {
    const widoczny = (e) => e && e.getClientRects().length > 0;
    const paski = () => ['#menu', '#pasek'].map((s) => document.querySelector(s)).filter(widoczny);
    const przeciecie = (a, b) => a.top < b.bottom && b.top < a.bottom && a.left < b.right && b.left < a.right;
    const wynik = [];
    const sprawdz = (nazwa, cel, przeszkody) => {
        cel.focus();
        const a = cel.getBoundingClientRect();
        for (const p of przeszkody) {
            if (!p.contains(cel) && przeciecie(a, p.getBoundingClientRect())) wynik.push(nazwa + ' pod ' + p.id);
        }
    };
    for (let nr = 1; nr <= 12; nr++) {
        sprawdz('p-pole' + nr, document.getElementById('p-pole' + nr), paski());
    }
    sprawdz('przycisk paska', document.querySelector('#pasek button'), paski().filter((p) => p.id !== 'pasek'));
    return wynik;
})()"""

# Kolor tła strony ma być taki sam jak zmienna --tlo z palety, więc probe z tą zmienną daje ten sam kolor
TLO_JAK_W_PALECIE = """(() => {
    const probe = document.createElement('div');
    probe.style.background = 'var(--tlo)';
    document.body.appendChild(probe);
    const tlo = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return tlo === getComputedStyle(document.body).backgroundColor;
})()"""

# Cele dotyku: odsyłacze i przyciski działów, ramy, paska i pola tekstowego
CELE_DOTYKU = """(() => [...document.querySelectorAll(
    'nav#menu .dzial, .rama-wiecej, .rama-znajdz button, .rama-znajdz input, #pasek button, .pole input'
)]
    .filter((e) => e.getClientRects().length > 0)
    .map((e) => {
        const r = e.getBoundingClientRect();
        return [e.textContent.trim() || e.id || e.className, Math.round(r.width), Math.round(r.height)];
    })
    .filter(([, szerokosc, wysokosc]) => szerokosc < 44 || wysokosc < 44))()"""


@pytest.fixture
def serwer(tmp_path: Path) -> Iterator[Serwer]:
    katalog = tmp_path / "www"
    katalog.mkdir()
    (katalog / "statyczne").symlink_to(STATYCZNE)
    srv = Serwer(katalog)
    yield srv
    srv.zamknij()


@pytest.fixture
def przegladarka(tmp_path: Path) -> Iterator[Przegladarka]:
    profil = tmp_path / "profil"
    profil.mkdir()
    przegl = Przegladarka(CHROMIUM, profil)
    yield przegl
    przegl.zamknij()


def _renderuj(tresc: str, *, panel: str = "", dolny: str = "", rama: Rama = RAMA, **kontekst: Any) -> str:
    szablon = (
        '{% extends "baza.html" %}'
        '{% from "skladniki.html" import naglowek, tabela, formularz, pasek, potwierdzenie, czynnosci, '
        "podsumowanie, wyniki with context %}"
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}" + panel + "{% endblock %}"
        "{% block pasek %}" + dolny + "{% endblock %}"
    )
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=rama, **kontekst)


def _lista(liczba: int) -> Tabela:
    return Tabela(
        id="lista",
        podpis="Lista pozycji",
        kolumny=(
            Kolumna(klucz="nazwa", naglowek="Nazwa"),
            Kolumna(klucz="kwota", naglowek="Kwota", rodzaj=RodzajKolumny.KWOTA),
        ),
        wiersze=tuple(
            Wiersz(
                id=str(nr),
                adres=f"/pozycja/{nr}",
                komorki=(Komorka(tekst=f"Pozycja {nr}"), Komorka(tekst=f"{nr},00 zł")),
            )
            for nr in range(1, liczba + 1)
        ),
        pusto=Pusto(zdanie="Brak pozycji."),
    )


def _zapis(etykieta: str, formularz: str, adres: str = "/zapisz") -> Czynnosc:
    return Czynnosc(
        etykieta=etykieta,
        adres=adres,
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="1",
        formularz=formularz,
    )


def _formularz_z_polem(pole: Pole) -> Formularz:
    return Formularz(
        id="faktura",
        zapis=_zapis("Zapisz", "faktura"),
        czesci=(Sekcja(tytul="Dane", pola=(pole,)),),
    )


@pytest.mark.parametrize("szerokosc", [320, 360, 390, 1000, 1180, 1280])
def test_przy_szerokosci_rama_i_tresc_nie_przewijaja_sie_w_bok(
    przegladarka: Przegladarka, serwer: Serwer, szerokosc: int
) -> None:
    # Długa nazwa firmy i oba pasy stoją w ramie, bo to one najczęściej rozszerzają stronę w bok
    rama = replace(
        RAMA,
        firma="Spółka testowa z bardzo długą nazwą, która musi zawijać się w ramie",
        srodowisko_testowe=True,
        tylko_odczyt="Kopia tylko do odczytu, zmiany nie są zapisywane.",
    )
    pole = Pole(klucz="nazwa", etykieta="Nazwa kontrahenta", rodzaj=RodzajPola.TEKST, wartosc="Ala")
    html = _renderuj(
        "{{ naglowek('Zakupy', 'Jedno zdanie o stanie.') }}{{ formularz(f) }}{{ tabela(t) }}",
        rama=rama,
        dolny="{{ pasek(p) }}",
        f=_formularz_z_polem(pole),
        t=_lista(12),
        p=PasekDzialan(glowna=_zapis("Zapisz", "faktura"), zdanie="Stan."),
    )
    przegladarka.ustaw_widok(szerokosc, 860)
    przegladarka.idz(serwer.strona("strona.html", html))
    assert przegladarka.js("document.documentElement.scrollWidth <= window.innerWidth") is True


@pytest.mark.parametrize("szerokosc", [320, 390])
def test_dolny_pasek_nie_zaslania_pola_ani_przycisku_przy_fokusie(
    przegladarka: Przegladarka, serwer: Serwer, szerokosc: int
) -> None:
    # Dwanaście pól, żeby każde z nich w którymś momencie przewinęło się pod dolny pasek
    pola = tuple(Pole(klucz=f"pole{nr}", etykieta=f"Pole {nr}", rodzaj=RodzajPola.TEKST) for nr in range(1, 13))
    # Przycisk zapisu stoi tylko w pasku, więc jedyny przycisk na stronie jest tym, który sprawdzamy
    formularz = Formularz(
        id="faktura",
        zapis=_zapis("Zapisz", "faktura"),
        czesci=(Sekcja(tytul="Dane", pola=pola),),
        przycisk=False,
    )
    html = _renderuj(
        "{{ naglowek('Faktura', 'Zdanie o stanie.') }}{{ formularz(f) }}",
        dolny="{{ pasek(p) }}",
        f=formularz,
        p=PasekDzialan(glowna=_zapis("Zapisz fakturę", "faktura"), zdanie="Stan."),
    )
    przegladarka.ustaw_widok(szerokosc, 700)
    przegladarka.idz(serwer.strona("strona.html", html))
    assert przegladarka.js(ZASLONIETE_PRZEZ_DOLNE_PASKI) == []


def test_okno_fokus_wchodzi_esc_zamyka_i_fokus_wraca(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/wiecej", 200, _renderuj("{{ naglowek('Więcej', 'Ustawienia programu.') }}<p>Treść.</p>"), naglowki=_HTML)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("<p>Lista.</p>")))
    przegladarka.js("document.querySelector('.rama-wiecej').focus()")
    przegladarka.klawisz("Enter", 13)
    # Po otwarciu fokus wchodzi w nagłówek strony w oknie, a nie zostaje za nim
    przegladarka.czekaj_js("document.getElementById('okno').open && document.activeElement.tagName === 'H1'")
    assert przegladarka.js("document.getElementById('okno-tresc').contains(document.activeElement)") is True
    przegladarka.klawisz("Escape", 27)
    # Zamknięcie oddaje fokus odsyłaczowi, który okno otworzył
    przegladarka.czekaj_js(
        "!document.getElementById('okno').open && document.activeElement === document.querySelector('.rama-wiecej')"
    )
    assert przegladarka.js("document.getElementById('okno').open") is False


def test_bez_javascriptu_odsylacz_okna_otwiera_strone(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/wiecej", 200, _renderuj("{{ naglowek('Więcej', 'Ustawienia programu.') }}"), naglowki=_HTML)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("<p>Lista.</p>")))
    # Współrzędne bierzemy, zanim JavaScript zostanie wyłączony, bo potem nie da się go uruchomić
    x, y = przegladarka.js(
        "(() => { const r = document.querySelector('.rama-wiecej').getBoundingClientRect();"
        " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
    )
    przegladarka.strona("Emulation.setScriptExecutionDisabled", {"value": True})
    przegladarka.strona(
        "Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1}
    )
    przegladarka.strona(
        "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1}
    )
    czekaj(lambda: "/wiecej" in serwer.odwiedzone)
    przegladarka.strona("Emulation.setScriptExecutionDisabled", {"value": False})
    przegladarka.czekaj_js("location.pathname === '/wiecej' && document.readyState === 'complete'")
    assert przegladarka.js("document.querySelector('h1').textContent") == "Więcej"


@pytest.mark.parametrize(
    ("motyw", "system", "schemat"),
    [
        ("systemowy", "light", "light"),
        ("systemowy", "dark", "dark"),
        ("jasny", "light", "light"),
        ("jasny", "dark", "light"),
        ("ciemny", "light", "dark"),
        ("ciemny", "dark", "dark"),
    ],
)
def test_motyw_systemowy_jasny_i_ciemny_daja_wlasciwy_wyglad(
    przegladarka: Przegladarka, serwer: Serwer, motyw: str, system: str, schemat: str
) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.strona(
        "Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": system}]}
    )
    html = _renderuj("{{ naglowek('Zakupy', 'Zdanie o stanie.') }}", rama=replace(RAMA, motyw=motyw))
    przegladarka.idz(serwer.strona("strona.html", html))
    # Wybór „jasny” albo „ciemny” przebija system, a „systemowy” zostawia go do przeglądarki
    assert przegladarka.js("getComputedStyle(document.documentElement).colorScheme") == schemat
    assert przegladarka.js(TLO_JAK_W_PALECIE) is True


def test_csp_lapie_styl_w_html_a_strona_programu_go_nie_ma(przegladarka: Przegladarka, serwer: Serwer) -> None:
    naglowki = (("Content-Type", "text/html; charset=utf-8"), ("Content-Security-Policy", CSP))
    przegladarka.dodaj_skrypt_przed_strona(REJESTR_CSP)
    # Kontrola: styl w znaczniku łamie CSP, więc jeśli lista zostaje pusta, to nie znaczy, że rejestr nie działa
    serwer.odpowiedz(
        "/kontrola.html",
        200,
        '<!doctype html><html lang="pl"><body><p style="color: red">Kontrola.</p></body></html>',
        naglowki=naglowki,
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.adres("/kontrola.html"))
    przegladarka.czekaj_js("window.__naruszenia.length > 0")
    assert any(nazwa.startswith("style-src") for nazwa in przegladarka.js("window.__naruszenia"))

    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST, wartosc="Ala")
    html = _renderuj(
        "{{ naglowek('Zakupy', 'Zdanie o stanie.') }}{{ formularz(f) }}{{ tabela(t) }}",
        panel="{{ podsumowanie(s) }}",
        dolny="{{ pasek(d) }}",
        f=_formularz_z_polem(pole),
        t=_lista(8),
        s=Podsumowanie(tytul="Razem", kwoty=(Para(etykieta="Netto", wartosc="1 000,00 zł"),)),
        d=PasekDzialan(glowna=_zapis("Zapisz fakturę", "faktura"), zdanie="Stan."),
    )
    serwer.odpowiedz("/strona.html", 200, html, naglowki=naglowki)
    przegladarka.idz(serwer.adres("/strona.html"))
    # Zdarzenia naruszeń przychodzą przy parsowaniu, więc krótkie oczekiwanie w stronie zdąży je zebrać
    przegladarka.js("new Promise((r) => setTimeout(r, 100))")
    assert przegladarka.js("window.__naruszenia") == []


def test_po_zapisie_liczby_w_menu_sie_odswiezaja(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przed = replace(RAMA, dzialy=_dzialy(""))
    po = replace(RAMA, dzialy=_dzialy("3"))
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    # Odpowiedź zapisu niesie całą stronę, a formularz podmienia z niej #ekran i #menu
    serwer.odpowiedz("/zapisz", 200, _renderuj("<p>Zapisano.</p>", rama=po), naglowki=_HTML)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", rama=przed, f=_formularz_z_polem(pole))))
    assert przegladarka.js("document.querySelector('#menu .licznik') === null") is True
    przegladarka.js("document.getElementById('p-nazwa').value = 'Ala'")
    przegladarka.js("document.getElementById('p-nazwa').form.requestSubmit()")
    przegladarka.czekaj_js("document.querySelector('#menu .licznik') !== null")
    assert przegladarka.js("document.querySelector('#menu .licznik').textContent.trim()") == "3"


def test_cele_dotyku_na_telefonie_maja_co_najmniej_44_px(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    html = _renderuj(
        "{{ naglowek('Zakupy', 'Zdanie o stanie.') }}{{ formularz(f) }}",
        dolny="{{ pasek(p) }}",
        f=_formularz_z_polem(pole),
        p=PasekDzialan(glowna=_zapis("Zapisz", "faktura"), zdanie="Stan."),
    )
    przegladarka.ustaw_widok(390, 844)
    przegladarka.idz(serwer.strona("strona.html", html))
    # Na telefonie i odsyłacz okna, i Znajdź są tylko ikoną, więc ich szerokość zależy od samego przycisku
    assert przegladarka.js(CELE_DOTYKU) == []


def test_zrzuty_wzornika_zapisuja_sie_w_katalogu_artefaktu(
    przegladarka: Przegladarka, serwer: Serwer, tmp_path: Path
) -> None:
    katalog = Path(os.environ["ZRZUTY_WZORNIKA"]) if os.environ.get("ZRZUTY_WZORNIKA") else tmp_path / "zrzuty"
    katalog.mkdir(parents=True, exist_ok=True)
    ekrany = [plik for plik in wzornik.zapisz(tmp_path / "wzornik") if plik.name.startswith("ekran-")]
    assert ekrany, "wzornik nie ma żadnego ekranu"
    for plik in ekrany:
        serwer.strona(plik.name, plik.read_text(encoding="utf-8"))

    # Rozmiary i motywy z docs/reguly/wyglad.md: 1280 × 860, 1180 × 820 i 390 × 844 w obu trybach
    rozmiary = ((1280, 860), (1180, 820), (390, 844))
    motywy = ("light", "dark")
    oczekiwane: list[Path] = []
    for plik in ekrany:
        przegladarka.idz(serwer.adres("/" + plik.name))
        przegladarka.czekaj_js("document.getElementById('ekran') !== null")
        for szerokosc, wysokosc in rozmiary:
            przegladarka.ustaw_widok(szerokosc, wysokosc)
            for motyw in motywy:
                przegladarka.strona(
                    "Emulation.setEmulatedMedia",
                    {"features": [{"name": "prefers-color-scheme", "value": motyw}]},
                )
                zdjecie = przegladarka.strona("Page.captureScreenshot", {"format": "png"})["data"]
                cel = katalog / f"{plik.stem}-{szerokosc}x{wysokosc}-{motyw}.png"
                cel.write_bytes(base64.b64decode(zdjecie))
                oczekiwane.append(cel)
    assert all(cel.stat().st_size > 0 for cel in oczekiwane)
    assert len(oczekiwane) == len(ekrany) * len(rozmiary) * len(motywy)
