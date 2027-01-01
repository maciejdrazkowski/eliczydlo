"""Kopiowanie do schowka i pobrania przez most okna, sprawdzone w prawdziwym Chromium.

Biegną wskazanym zmienną `CHROMIUM`. Bez niej pomijają się z powodem, więc bieg bez przeglądarki
tych punktów nie dowodzi. Atrapy mostu i schowka podmieniają tylko granicę z programem i systemem,
reszta to zwykły skrypt strony.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Rama
from tests.strona.przegladarka import Przegladarka, Serwer

STATYCZNE = Path(strona.__file__).parent / "statyczne"
CHROMIUM = os.environ.get("CHROMIUM", "")

pytestmark = pytest.mark.skipif(
    not CHROMIUM or not Path(CHROMIUM).exists(),
    reason="brak Chromium w zmiennej CHROMIUM; te punkty biegną w jobie z przeglądarką",
)

RAMA = Rama(
    firma="Firma testowa",
    adres_firm="/firmy",
    okres="Styczeń 2027",
    adres_okresow="/okres?miesiac=2027-01",
    znajdz="/znajdz",
)

# Znacznik znika przy każdym przejściu na inny adres, więc jego obecność dowodzi, że strona nie nawigowała
ZNACZNIK = "window.__znacznik = 'ta-strona';"

# Atrapa mostu zapisuje każde wywołanie zapisu. Nie ma zwrotu, więc skrypt strony czeka tylko na wysłanie
ATRAPA_MOSTU = """(() => {
    window.__most = [];
    window.pywebview = {
        _returnValuesCallbacks: {},
        _jsApiCallback: (funkcja, argumenty) => { window.__most.push({ funkcja, nazwa: argumenty[0], dane: argumenty[1] }); },
    };
})();"""

# Most, który rzuca przy każdym wywołaniu, tak jak zmieniony wewnętrzny interfejs okna
MOST_Z_BLEDEM = """(() => {
    window.pywebview = {
        _returnValuesCallbacks: {},
        _jsApiCallback: () => { throw new Error('most nie odpowiada'); },
    };
})();"""

# Zapis do schowka zostaje w tablicy, a odmowa schowka idzie jako odrzucona obietnica
SCHOWEK_OK = """Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: (t) => { window.__schowek = (window.__schowek || []).concat([t]); return Promise.resolve(); } },
    configurable: true,
});"""

SCHOWEK_ODMOWA = """Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: () => Promise.reject(new Error('odmowa')) },
    configurable: true,
});"""

SCHOWEK_BRAK = """Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });"""

# Kopiowanie zwraca wynik obok przycisku, bo tam użytkownik patrzy
WYNIK_OBOK = "document.querySelector('[data-kopiuj]').nextElementSibling"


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


def _renderuj(tresc: str, **kontekst: Any) -> str:
    szablon = (
        '{% extends "baza.html" %}'
        '{% from "skladniki.html" import naglowek, tabela, formularz, pasek, potwierdzenie, czynnosci, '
        "podsumowanie, wyniki with context %}"
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}{% endblock %}"
        "{% block pasek %}{% endblock %}"
    )
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=RAMA, **kontekst)


PRZYCISK_KOPIUJ = (
    '<p><button type="button" class="przycisk kopiuj" data-kopiuj="4674,00" aria-label="Kopiuj: kwota">Kopiuj</button></p>'
)


def test_udane_kopiowanie_pokazuje_skopiowano(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(PRZYCISK_KOPIUJ)))
    przegladarka.js(SCHOWEK_OK)
    przegladarka.js("document.querySelector('[data-kopiuj]').click()")
    przegladarka.czekaj_js(f"{WYNIK_OBOK}?.textContent === 'Skopiowano.'")
    assert przegladarka.js("window.__schowek") == ["4674,00"]
    assert przegladarka.js(f"{WYNIK_OBOK}.className") == "drugorzedna"


def test_odmowa_schowka_pokazuje_nieudane_kopiowanie(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(PRZYCISK_KOPIUJ)))
    przegladarka.js(SCHOWEK_ODMOWA)
    przegladarka.js("document.querySelector('[data-kopiuj]').click()")
    przegladarka.czekaj_js(f"{WYNIK_OBOK}?.textContent?.startsWith('Nie udało się skopiować')")
    assert przegladarka.js(f"{WYNIK_OBOK}.className") == "ton-blad"
    assert przegladarka.js(f"{WYNIK_OBOK}.getAttribute('role')") == "status"


def test_brak_schowka_jest_nieudanym_kopiowaniem(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(PRZYCISK_KOPIUJ)))
    przegladarka.js(SCHOWEK_BRAK)
    przegladarka.js("document.querySelector('[data-kopiuj]').click()")
    przegladarka.czekaj_js(f"{WYNIK_OBOK}?.textContent?.startsWith('Nie udało się skopiować')")
    assert przegladarka.js(f"{WYNIK_OBOK}.className") == "ton-blad"


FORMULARZ_POBRANIA = (
    '<form method="post" action="/pobierz-formularz" data-pobranie>'
    '<input type="hidden" name="csrf" value="token">'
    '<input type="hidden" name="format" value="pdf">'
    '<button type="submit" class="przycisk">Pobierz kody</button>'
    "</form>"
)

ODNOSNIK_POBRANIA = '<a href="/pobierz-link" data-pobranie download="kody.pdf">Pobierz kody</a>'


def test_formularz_post_z_mostem_oddaje_plik_bez_drugiego_zapytania(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    serwer.odpowiedz(
        "/pobierz-formularz",
        200,
        b"%PDF-1.4",
        naglowki=(("Content-Type", "application/pdf"), ("Content-Disposition", 'attachment; filename="kody.pdf"')),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(FORMULARZ_POBRANIA)))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js(ZNACZNIK)
    przegladarka.js("document.querySelector('form[data-pobranie] button').click()")
    przegladarka.czekaj_js("window.__most.length === 1")
    wywolanie = przegladarka.js("window.__most[0]")
    assert wywolanie == {
        "funkcja": "zapisz_pobranie",
        "nazwa": "kody.pdf",
        "dane": base64.b64encode(b"%PDF-1.4").decode("ascii"),
    }
    # Zwykła wysyłka po awarii mostu dałaby drugie POST; tu ma być jedno i brak nawigacji
    assert [z.sciezka for z in serwer.zapytania] == ["/pobierz-formularz"]
    assert przegladarka.js("window.__znacznik") == "ta-strona"


@pytest.mark.parametrize(
    ("wyzwalacz", "klik", "sciezka"),
    [
        (FORMULARZ_POBRANIA, "document.querySelector('form[data-pobranie] button').click()", "/pobierz-formularz"),
        (ODNOSNIK_POBRANIA, "document.querySelector('a[data-pobranie]').click()", "/pobierz-link"),
    ],
)
def test_most_rzucajacy_blad_pokazuje_awarie_i_nie_wraca_do_zwyklego_pobrania(
    przegladarka: Przegladarka, serwer: Serwer, wyzwalacz: str, klik: str, sciezka: str
) -> None:
    serwer.odpowiedz(
        sciezka,
        200,
        b"%PDF-1.4",
        naglowki=(("Content-Type", "application/pdf"), ("Content-Disposition", 'attachment; filename="kody.pdf"')),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(wyzwalacz)))
    przegladarka.js(MOST_Z_BLEDEM)
    przegladarka.js(ZNACZNIK)
    przegladarka.js(klik)
    przegladarka.czekaj_js("document.querySelector('[data-awaria-pobrania]') !== null")
    assert przegladarka.js("document.querySelector('[data-awaria-pobrania]').getAttribute('role')") == "alert"
    assert przegladarka.js("document.querySelector('[data-awaria-pobrania]').textContent") == (
        "Nie udało się zapisać pliku: most nie odpowiada."
    )
    # Po awarii mostu nie ma drugiego pobrania ani wysyłki, a strona zostaje na miejscu
    assert [z.sciezka for z in serwer.zapytania].count(sciezka) + serwer.odwiedzone.count(sciezka) == 1
    assert przegladarka.js("window.__znacznik") == "ta-strona"


def test_pusta_odpowiedz_nie_trafia_do_mostu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz(
        "/pobierz-formularz",
        200,
        b"",
        naglowki=(("Content-Type", "application/pdf"), ("Content-Disposition", 'attachment; filename="kody.pdf"')),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(FORMULARZ_POBRANIA)))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js("document.querySelector('form[data-pobranie] button').click()")
    przegladarka.czekaj_js("document.querySelector('[data-awaria-pobrania]') !== null")
    assert przegladarka.js("window.__most.length") == 0
    assert przegladarka.js("document.querySelector('[data-awaria-pobrania]').textContent") == (
        "Nie udało się zapisać pliku: serwer odpowiedział pustą treścią."
    )


def test_odpowiedz_bez_nazwy_pliku_nie_trafia_do_mostu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/pobierz-formularz", 200, b"%PDF-1.4", naglowki=(("Content-Type", "application/pdf"),))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj(FORMULARZ_POBRANIA)))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js("document.querySelector('form[data-pobranie] button').click()")
    przegladarka.czekaj_js("document.querySelector('[data-awaria-pobrania]') !== null")
    assert przegladarka.js("window.__most.length") == 0
    assert przegladarka.js("document.querySelector('[data-awaria-pobrania]').textContent") == (
        "Nie udało się zapisać pliku: serwer nie podał nazwy pliku."
    )
