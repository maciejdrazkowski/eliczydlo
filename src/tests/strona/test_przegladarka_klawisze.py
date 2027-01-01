"""Klawisze skryptu `klawisze.js` i kalendarza, sprawdzone w prawdziwym Chromium po skutku naciśnięcia.

Biegną wskazanym zmienną `CHROMIUM`. Bez niej pomijają się z powodem, więc bieg bez przeglądarki
tych punktów nie dowodzi. Asercje dotyczą fokusu, wartości i wysyłek, a nie napisów w źródle skryptu.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Formularz,
    Kolumna,
    Komorka,
    Pole,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajKolumny,
    RodzajPola,
    Sekcja,
    Tabela,
    Wiersz,
    Zgoda,
    ZgodyTabeli,
)
from tests.strona.przegladarka import CTRL, Przegladarka, Serwer, czekaj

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

# Zapisuje, czy skrypt odwołał domyślne działanie klawisza. Nasłuch na oknie działa po dokumencie, więc widzi wynik
ZAPOBIEGANIE = """window.addEventListener('keydown', (e) => { window.__zapobiegniete = e.defaultPrevented; });"""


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


def _renderuj(tresc: str, *, rama: Rama = RAMA, **kontekst: Any) -> str:
    szablon = (
        '{% extends "baza.html" %}'
        '{% from "skladniki.html" import naglowek, tabela, formularz, pasek, potwierdzenie, czynnosci, '
        "podsumowanie, wyniki with context %}"
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}{% endblock %}"
        "{% block pasek %}{% endblock %}"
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


def _formularz_z_polem(pole: Pole) -> Formularz:
    zapis = Czynnosc(etykieta="Zapisz", adres="/zapisz", rodzaj=RodzajCzynnosci.ZAPIS, id_polecenia="1", formularz="faktura")
    return Formularz(id="faktura", zapis=zapis, czesci=(Sekcja(tytul="Dane", pola=(pole,)),))


def _otworz_kalendarz(przegladarka: Przegladarka, serwer: Serwer, wartosc: str) -> None:
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc=wartosc)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")


def test_spacja_na_wierszu_zmienia_zgode_i_wysyla_przelicz(przegladarka: Przegladarka, serwer: Serwer) -> None:
    zgody = ZgodyTabeli(
        id="zgody-1",
        przyjmij=Czynnosc(
            etykieta="Przyjmij zgody", adres="/zgody", rodzaj=RodzajCzynnosci.ZAPIS, id_polecenia="7", formularz="zgody-1"
        ),
        przelicz="/przelicz",
    )
    wiersz = Wiersz(
        id="12",
        adres="/pozycja/12",
        komorki=(Komorka(tekst="Papier"), Komorka(tekst="57,00 zł")),
        zgoda=Zgoda.PUSTA,
        kod="A1",
    )
    tabela = Tabela(
        id="lista",
        podpis="Lista",
        kolumny=(Kolumna(klucz="nazwa", naglowek="Nazwa"), Kolumna(klucz="kwota", naglowek="Kwota", rodzaj=RodzajKolumny.KWOTA)),
        wiersze=(wiersz,),
        pusto=Pusto(zdanie="Brak."),
        zgody=zgody,
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=tabela)))
    przegladarka.js(ZNACZNIK)
    przegladarka.js("document.querySelector('#tresc tbody tr a').focus()")

    przegladarka.klawisz(" ", 32)
    assert przegladarka.js("document.querySelector('input.zgoda-wiersza').checked") is True
    czekaj(
        lambda: any(
            z.sciezka == "/przelicz" and parse_qs(z.cialo).get("zgoda") == ["12:A1"] for z in serwer.zapytania
        )
    )

    przegladarka.klawisz(" ", 32)
    assert przegladarka.js("document.querySelector('input.zgoda-wiersza').checked") is False
    # Spacja należy do zgody, a odsyłacz wiersza nie jest otwierany ani nie zmienia adresu
    assert przegladarka.js("window.__znacznik") == "ta-strona"
    assert [z for z in serwer.odwiedzone if z.startswith("/pozycja")] == []


def test_strzalka_w_gore_na_liscie_wraca_o_jeden_wiersz(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=_lista(8))))
    przegladarka.js("document.querySelectorAll('#tresc tbody tr a')[3].focus()")
    przegladarka.klawisz("ArrowUp", 38)
    assert przegladarka.js("document.activeElement.getAttribute('href')") == "/pozycja/3"
    # Z pierwszego wiersza strzałka w górę zostaje na nim, bo nie ma wiersza wyżej
    przegladarka.klawisz("ArrowUp", 38)
    przegladarka.klawisz("ArrowUp", 38)
    assert przegladarka.js("document.activeElement.getAttribute('href')") == "/pozycja/1"


def test_ctrl_k_przenosi_fokus_do_pola_znajdz_takze_z_pola_tekstowego(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js("document.getElementById('p-nazwa').focus()")
    przegladarka.klawisz("k", 75, modyfikatory=CTRL)
    assert przegladarka.js("document.activeElement.id") == "rama-szukaj"


def test_slash_z_listy_otwiera_szukanie(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=_lista(8))))
    przegladarka.js("document.querySelector('#tresc tbody tr a').focus()")
    przegladarka.klawisz("/", 191)
    assert przegladarka.js("document.activeElement.id") == "rama-szukaj"


def test_slash_w_polu_tekstowym_zostaje_zwyklym_znakiem(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js(ZAPOBIEGANIE)
    przegladarka.js("document.getElementById('p-nazwa').focus()")
    przegladarka.klawisz("/", 191)
    assert przegladarka.js("document.activeElement.id") == "p-nazwa"
    assert przegladarka.js("window.__zapobiegniete") is False


def test_esc_w_szukaniu_czysci_pole_i_zostawia_fokus(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("<p>Tekst.</p>")))
    przegladarka.js("(() => { const p = document.getElementById('rama-szukaj'); p.focus(); p.value = 'faktura'; })()")
    przegladarka.klawisz("Escape", 27)
    assert przegladarka.js("document.getElementById('rama-szukaj').value") == ""
    assert przegladarka.js("document.activeElement.id") == "rama-szukaj"


def test_esc_na_wyniku_wraca_do_pola_szukania(przegladarka: Przegladarka, serwer: Serwer) -> None:
    wyniki = (
        Czynnosc(etykieta="Faktura FV/2026/16", adres="/faktury/16"),
        Czynnosc(etykieta="Kontrahent Alfa", adres="/kontrahenci/1"),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ wyniki(w) }}", w=wyniki)))
    przegladarka.js("document.getElementById('rama-szukaj').focus()")
    przegladarka.klawisz("ArrowDown", 40)
    przegladarka.klawisz("ArrowDown", 40)
    przegladarka.klawisz("Escape", 27)
    assert przegladarka.js("document.activeElement.id") == "rama-szukaj"


def test_strzalka_w_gore_z_pierwszego_wyniku_wraca_do_pola(przegladarka: Przegladarka, serwer: Serwer) -> None:
    wyniki = (
        Czynnosc(etykieta="Faktura FV/2026/16", adres="/faktury/16"),
        Czynnosc(etykieta="Kontrahent Alfa", adres="/kontrahenci/1"),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ wyniki(w) }}", w=wyniki)))
    przegladarka.js("document.getElementById('rama-szukaj').focus()")
    przegladarka.klawisz("ArrowDown", 40)
    assert przegladarka.js("document.activeElement.getAttribute('href')") == "/faktury/16"
    przegladarka.klawisz("ArrowUp", 38)
    assert przegladarka.js("document.activeElement.id") == "rama-szukaj"


def test_strzalki_w_kalendarzu_przesuwaja_zaznaczony_dzien(przegladarka: Przegladarka, serwer: Serwer) -> None:
    _otworz_kalendarz(przegladarka, serwer, "03.01.2027")
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "03.01.2027"
    przegladarka.klawisz("ArrowRight", 39)
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "04.01.2027"
    przegladarka.klawisz("ArrowDown", 40)
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "11.01.2027"
    przegladarka.klawisz("ArrowLeft", 37)
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "10.01.2027"
    przegladarka.klawisz("ArrowUp", 38)
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "03.01.2027"


def test_page_down_i_page_up_zmieniaja_miesiac_i_przycinaja_dzien(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    # Z 31 stycznia PageDown idzie na luty, gdzie dnia 31 nie ma, więc zostaje 28; PageUp wraca z 28, nie z 31
    _otworz_kalendarz(przegladarka, serwer, "31.01.2027")
    przegladarka.klawisz("PageDown", 34)
    assert przegladarka.js("document.querySelector('.kalendarz-gora h2').textContent") == "luty 2027"
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "28.02.2027"
    przegladarka.klawisz("PageUp", 33)
    assert przegladarka.js("document.querySelector('.kalendarz-gora h2').textContent") == "styczeń 2027"
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "28.01.2027"
