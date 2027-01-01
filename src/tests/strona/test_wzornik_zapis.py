"""Zapis wzornika: strony leżą obok kopii plików statycznych, a każde odwołanie do pliku statycznego wskazuje istniejący plik."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import eliczydlo.strona as strona
from eliczydlo.strona import wzornik

STATYCZNE = Path(strona.__file__).parent / "statyczne"
URL_W_ARKUSZU = re.compile(r"""url\(\s*["']?([^"')\s]+)""")


class _Odwolania(HTMLParser):
    # Zbiera href i src, bo tylko one wskazują plik: arkusze, skrypty, ikony w <use> i ikona strony
    def __init__(self) -> None:
        super().__init__()
        self.adresy: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for nazwa, wartosc in attrs:
            if nazwa in ("href", "src") and wartosc and wartosc.startswith(("/statyczne/", "statyczne/")):
                self.adresy.append(wartosc)


def _brakujace_na_stronie(plik: Path, html: str) -> list[str]:
    # Odwołanie z `/` zaczyna się od korzenia dysku, więc przy otwarciu z dysku nie istnieje; inne liczymy względem strony
    czujka = _Odwolania()
    czujka.feed(html)
    return [
        adres
        for adres in czujka.adresy
        if adres.startswith("/") or not (plik.parent / adres.split("#")[0]).is_file()
    ]


def _brakujace_w_arkuszu(arkusz: Path) -> list[str]:
    # Adresy `url(...)` liczymy względem arkusza, bo tak przeglądarka rozwiązuje je z pliku
    tekst = arkusz.read_text(encoding="utf-8")
    return [
        adres
        for adres in URL_W_ARKUSZU.findall(tekst)
        if not adres.startswith(("data:", "#")) and (adres.startswith("/") or not (arkusz.parent / adres).is_file())
    ]


def test_zapisz_kopiuje_wszystkie_pliki_statyczne(tmp_path: Path) -> None:
    wzornik.zapisz(tmp_path)
    zrodlo = {plik.relative_to(STATYCZNE) for plik in STATYCZNE.rglob("*") if plik.is_file()}
    kopia = {plik.relative_to(tmp_path / "statyczne") for plik in (tmp_path / "statyczne").rglob("*") if plik.is_file()}
    assert kopia == zrodlo
    assert (tmp_path / "statyczne" / "czcionki" / "IBMPlexSans-Regular.ttf").is_file()


def test_kazde_odwolanie_do_pliku_statycznego_na_stronie_wskazuje_istniejacy_plik(tmp_path: Path) -> None:
    pliki = wzornik.zapisz(tmp_path)
    odwolania = 0
    for plik in pliki:
        html = plik.read_text(encoding="utf-8")
        czujka = _Odwolania()
        czujka.feed(html)
        odwolania += len(czujka.adresy)
        assert _brakujace_na_stronie(plik, html) == [], plik.name
    assert odwolania > 0


def test_odwolania_w_arkuszach_wskazuja_istniejace_pliki(tmp_path: Path) -> None:
    wzornik.zapisz(tmp_path)
    arkusze = list((tmp_path / "statyczne").rglob("*.css"))
    assert arkusze
    assert any(URL_W_ARKUSZU.search(arkusz.read_text(encoding="utf-8")) for arkusz in arkusze)
    for arkusz in arkusze:
        assert _brakujace_w_arkuszu(arkusz) == [], arkusz.name


def test_sprawdzenie_lapie_odwolania_do_brakujacych_plikow(tmp_path: Path) -> None:
    # Próba, która ma dać naruszenia: absolutny adres, adres względny do braku i brak pliku przy ikonie w <use>
    html = (
        '<link rel="stylesheet" href="/statyczne/zmienne.css">'
        '<link rel="stylesheet" href="statyczne/brak.css">'
        '<svg><use href="statyczne/ikony.svg#dzis"/></svg>'
    )
    assert _brakujace_na_stronie(tmp_path / "strona.html", html) == [
        "/statyczne/zmienne.css",
        "statyczne/brak.css",
        "statyczne/ikony.svg#dzis",
    ]
    arkusz = tmp_path / "uklad.css"
    arkusz.write_text('@font-face { src: url("/statyczne/czcionki/x.ttf"); }', encoding="utf-8")
    assert _brakujace_w_arkuszu(arkusz) == ["/statyczne/czcionki/x.ttf"]
