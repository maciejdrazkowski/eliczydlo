"""Układ pól i zgód, zmierzony w prawdziwym Chromium: szerokość bloku zgody, pole zgody w tabeli i siatka kalendarza.

Biegną wskazanym zmienną `CHROMIUM`. Bez niej pomijają się z powodem, więc bieg bez przeglądarki
tych punktów nie dowodzi. Każdy test składa własną stronę z makr `skladniki.html` i mierzy ją na żywo.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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
    WymaganaZgoda,
    Zgoda,
    ZgodyTabeli,
)
from tests.strona.przegladarka import Przegladarka, Serwer

STATYCZNE = Path(strona.__file__).parent / "statyczne"
CHROMIUM = os.environ.get("CHROMIUM", "")

pytestmark = pytest.mark.skipif(
    not CHROMIUM or not Path(CHROMIUM).exists(),
    reason="brak Chromium w zmiennej CHROMIUM; te punkty biegną w jobie z przeglądarką",
)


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


def _renderuj(tresc: str, *, rama: Rama | None = None, **kontekst: Any) -> str:
    rama = rama or Rama(
        firma="Firma testowa",
        adres_firm="/firmy",
        okres="Styczeń 2027",
        adres_okresow="/okres?miesiac=2027-01",
        znajdz="/znajdz",
    )
    szablon = (
        '{% extends "baza.html" %}'
        '{% from "skladniki.html" import naglowek, tabela, formularz, pasek, potwierdzenie, czynnosci, '
        "podsumowanie, wyniki with context %}"
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}{% endblock %}"
        "{% block pasek %}{% endblock %}"
    )
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=rama, **kontekst)


def _zapis(formularz: str) -> Czynnosc:
    return Czynnosc(etykieta="Zapisz", adres="/zapisz", rodzaj=RodzajCzynnosci.ZAPIS, id_polecenia="1", formularz=formularz)


def test_blok_zgody_w_formularzu_ma_szerokosc_formularza(przegladarka: Przegladarka, serwer: Serwer) -> None:
    # Pole zgody w wierszu tabeli nie może przejąć stylu bloku zgody: wtedy blok miałby 16 px szerokości
    zgoda = WymaganaZgoda(
        klucz="zgoda_art9a",
        ostrzezenie="Zgoda na wysyłkę przed terminem",
        tresc="Faktura pójdzie do urzędu od razu. Znam ryzyko i je akceptuję.",
    )
    formularz = Formularz(
        id="faktura",
        zapis=_zapis("faktura"),
        czesci=(Sekcja(tytul="Dane", pola=(Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST),)),),
        zgody=(zgoda,),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=formularz)))
    szerokosci = przegladarka.js(
        """(() => [
            document.querySelector('.zgoda').getBoundingClientRect().width,
            document.querySelector('form.formularz').getBoundingClientRect().width,
        ])()"""
    )
    assert szerokosci[0] >= 200
    assert szerokosci[0] >= szerokosci[1] - 1


def test_pole_zgody_w_wierszu_tabeli_ma_pudelko_16_px(przegladarka: Przegladarka, serwer: Serwer) -> None:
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
    pudelko = przegladarka.js(
        """(() => {
            const pole = document.querySelector('tbody input.zgoda-wiersza');
            const r = pole.getBoundingClientRect();
            return [r.width, r.height, document.querySelectorAll('tbody .zgoda').length];
        })()"""
    )
    assert pudelko == [16, 16, 0]


@pytest.mark.parametrize(
    ("miesiac", "dzien", "indeks"),
    [
        # 1 listopada 2026 to niedziela (siódma kolumna), 1 stycznia 2027 to piątek (piąta kolumna)
        ("2026-11", "01.11.2026", 6),
        ("2027-01", "01.01.2027", 4),
    ],
)
def test_pierwszy_dzien_miesiaca_stoi_w_kolumnie_swojego_dnia_tygodnia(
    przegladarka: Przegladarka, serwer: Serwer, miesiac: str, dzien: str, indeks: int
) -> None:
    rama = Rama(
        firma="Firma testowa",
        adres_firm="/firmy",
        okres="Miesiąc testowy",
        adres_okresow=f"/okres?miesiac={miesiac}",
        znajdz="/znajdz",
    )
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc="")
    formularz = Formularz(id="faktura", zapis=_zapis("faktura"), czesci=(Sekcja(tytul="Dane", pola=(pole,)),))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", rama=rama, f=formularz)))
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    wynik = przegladarka.js(
        f"""(() => {{
            const nazwy = [...document.querySelectorAll('.kalendarz-dzien-tygodnia')];
            const lewe = nazwy.map((n) => Math.round(n.getBoundingClientRect().left));
            const pierwszy = document.querySelector('[aria-label="{dzien}"]').getBoundingClientRect().left;
            return [nazwy.length, new Set(lewe).size, Math.abs(pierwszy - lewe[{indeks}]) < 1];
        }})()"""
    )
    assert wynik == [7, 7, True]
