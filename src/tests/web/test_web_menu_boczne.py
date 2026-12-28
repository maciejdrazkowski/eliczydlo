"""Każdy ekran z menu pokazuje całe menu boczne (i „Więcej” na telefonie).

Błąd z zrzutów nowego wyglądu: trasy Podatki, VAT i JPK oraz Skrzynka
podawały szablonowi własną zmienną `nawigacja` (wybór miesiąca), która w
`ekrany.strona_ekranu` (`**kontekst` na końcu) przesłaniała menu podmiotu —
menu boczne wychodziło puste, a „Więcej” na telefonie otwierało pustą listę.
Wybór miesiąca nazywa się teraz `nawigacja_miesiaca`. Test przechodzi po
WSZYSTKICH ekranach zarejestrowanych na stronie, więc kolejny konflikt nazw
kontekstu trasy z kontekstem powłoki wychodzi od razu, na ekranie, który go ma.

Ekran drugiego toru (księgi handlowe) sprawdzany jest na spółce, reszta na
JDG — każda trasa raz, w torze, w którym jest w menu.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from eliczydlo.uslugi import nawigacja
from eliczydlo.web import ekrany

OKRES = "2026-11"

#: Forma prawna, w której ekran danego toru jest w menu (każdy tor ma jedną reprezentantkę).
_FORMA_DLA_TORU = {
    nawigacja.TOR_OBA: "jdg",
    nawigacja.TOR_KPIR: "jdg",
    nawigacja.TOR_JDG: "jdg",
    nawigacja.TOR_KSIEGI_HANDLOWE: "sp_zoo",
    nawigacja.TOR_SPOLKA_CYWILNA: "sp_cywilna",
}


def _przypadki() -> list[object]:
    przypadki: list[object] = []
    for wpis in ekrany.zaladuj():
        tor = nawigacja.tor_ekranu(wpis.ekran.klucz)
        forma = _FORMA_DLA_TORU[tor]
        przypadki.append(pytest.param(wpis.ekran.klucz, forma, id=wpis.ekran.klucz))
    return przypadki


def _menu_boczne(html: str) -> str:
    trafienie = re.search(r'<nav id="menu"[^>]*>(.*?)</nav>', html, re.S)
    assert trafienie, "strona bez menu bocznego <nav id=menu>"
    return trafienie.group(1)


@pytest.mark.parametrize(("klucz", "forma_prawna"), _przypadki())
def test_ekran_ma_cale_menu_boczne(klient, csrf_sesji, ustawienia, klucz, forma_prawna):
    sciezki = {w.ekran.klucz: w.ekran.sciezka for w in klient.app.state.rejestr}
    menu = ekrany.menu_dla(ustawienia.cfg, sqlite3.connect(":memory:"), "/", klient.app.state.rejestr, okres=OKRES)
    assert any(z.sciezka == sciezki[klucz] for p in menu for z in p.zakladki), (
        f"ekranu {klucz!r} nie ma w menu toru {forma_prawna}"
    )

    odp = klient.get(sciezki[klucz])
    assert odp.status_code == 200, odp.text
    assert 'class="uklad-aplikacji"' in odp.text

    nav = _menu_boczne(odp.text)
    # Link niesie miesiąc nagłówka (`?okres=`), więc porównujemy ścieżkę przed znakiem zapytania.
    odnosniki = {href.split("?", 1)[0] for href in re.findall(r'href="([^"]*)"', nav)}
    brakujace = [f"{p.etykieta} ({p.sciezka})" for p in menu if p.sciezka not in odnosniki]
    assert not brakujace, f"{sciezki[klucz]}: menu boczne bez pozycji {brakujace}"
    assert 'aria-current="page"' in nav, "ekran nie jest zaznaczony w menu"

    # „Więcej” na telefonie otwiera to samo menu (#menu) — pasek musi być na stronie.
    assert '<nav class="dolny-pasek"' in odp.text and 'href="#menu"' in odp.text
