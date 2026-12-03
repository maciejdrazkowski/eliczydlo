"""Sprawdzenie strony przed publikacją; uruchamiane w workflow i lokalnie: python3 .github/sprawdz_strone.py

Sam html.parser z biblioteki standardowej niczego nie odrzuca, więc reguły są tutaj:
domknięte elementy, unikalne id, alt przy każdym obrazie, istniejące pliki lokalne,
brak zasobów z innych serwerów, brak pauz i półpauz w tekście, zrzuty do 300 KB.
Wypisuje wszystkie znalezione błędy i kończy się kodem 1, gdy jest choć jeden.
"""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO = Path(__file__).resolve().parent.parent
KORZEN = REPO / "strona"
# Zrzuty mają jedno miejsce: docs/zrzuty/. Strona odwołuje się do nich jako zrzuty/…,
# a workflow strona.yml kopiuje je tam przy publikacji.
ZRZUTY = REPO / "docs" / "zrzuty"
PUSTE = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
ZASOBY = {("img", "src"), ("script", "src"), ("link", "href"), ("source", "src"), ("source", "srcset"), ("iframe", "src")}
NIELOKALNE = ("http:", "https:", "data:", "mailto:", "tel:", "javascript:")
MAKS_ZRZUT = 300 * 1024
TEKSTOWE = {"alt", "title", "aria-label", "content"}


class Parser(HTMLParser):
    def __init__(self, plik: Path) -> None:
        super().__init__(convert_charrefs=True)
        self.plik = plik
        self.bledy: list[str] = []
        self.stos: list[tuple[str, int]] = []
        self.idy: dict[str, int] = {}
        self.kotwice: list[tuple[str, int]] = []
        self.doctype = False
        self.h1 = 0
        self.tytul = False
        self.viewport = False
        self.tekst_w: list[str] = []

    def blad(self, opis: str) -> None:
        self.bledy.append(f"{self.plik.name}:{self.getpos()[0]}: {opis}")

    def handle_decl(self, decl: str) -> None:
        if decl.lower() == "doctype html":
            self.doctype = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "html" and a.get("lang") != "pl":
            self.blad('element <html> bez lang="pl"')
        if tag == "h1":
            self.h1 += 1
        if tag == "title":
            self.tytul = True
        if tag == "meta" and a.get("name") == "viewport":
            self.viewport = True
        if tag == "img" and not a.get("alt"):
            self.blad("obraz bez opisu alt")
        if (ident := a.get("id")) is not None:
            if ident in self.idy:
                self.blad(f'id="{ident}" powtórzone (pierwsze w linii {self.idy[ident]})')
            self.idy[ident] = self.getpos()[0]
        for nazwa, wartosc in attrs:
            if wartosc is None:
                continue
            if nazwa in TEKSTOWE:
                self.sprawdz_pauzy(wartosc)
            if nazwa.startswith("aria-labelledby"):
                for cel in wartosc.split():
                    self.kotwice.append((cel, self.getpos()[0]))
            if nazwa not in ("href", "src", "srcset"):
                continue
            if wartosc.strip() == "":
                self.blad(f"pusty atrybut {nazwa} w <{tag}>")
                continue
            adres = wartosc.split()[0] if nazwa == "srcset" else wartosc
            if (tag, nazwa) in ZASOBY and adres.startswith(("http:", "https:", "//")):
                self.blad(f"zasób z innego serwera: {adres}")
            if adres.startswith("mailto:"):
                self.blad("adres e-mail na stronie")
            self.sprawdz_lokalny(adres)
        if tag not in PUSTE:
            self.stos.append((tag, self.getpos()[0]))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in PUSTE:
            self.stos.pop()

    def handle_endtag(self, tag: str) -> None:
        if tag in PUSTE:
            self.blad(f"zamknięcie elementu pustego </{tag}>")
            return
        if not self.stos:
            self.blad(f"</{tag}> bez otwarcia")
            return
        otwarty, linia = self.stos.pop()
        if otwarty != tag:
            self.blad(f"</{tag}> zamyka <{otwarty}> z linii {linia}")

    def handle_data(self, data: str) -> None:
        if self.stos and self.stos[-1][0] in ("script", "style"):
            return
        self.sprawdz_pauzy(data)

    def sprawdz_pauzy(self, tekst: str) -> None:
        for znak, nazwa in (("\u2014", "pauza"), ("\u2013", "półpauza")):
            if znak in tekst:
                self.blad(f"{nazwa} w tekście strony")

    def sprawdz_lokalny(self, adres: str) -> None:
        if adres.startswith(NIELOKALNE) or adres.startswith("//"):
            return
        if adres.startswith("#"):
            if adres != "#":
                self.kotwice.append((adres[1:], self.getpos()[0]))
            return
        sciezka = unquote(urlsplit(adres).path)
        if not sciezka:
            return
        wzgledna = sciezka.lstrip("/")
        if wzgledna.startswith("zrzuty/"):
            baza = ZRZUTY
            cel = (ZRZUTY / wzgledna.removeprefix("zrzuty/")).resolve()
        else:
            baza = KORZEN
            cel = (KORZEN / wzgledna).resolve()
        if sciezka.endswith("/"):
            cel = cel / "index.html"
        if baza not in cel.parents and cel != baza:
            self.blad(f"ścieżka poza stroną: {adres}")
        elif not cel.is_file():
            self.blad(f"brak pliku: {adres}")

    def zakoncz(self) -> None:
        self.close()
        for tag, linia in self.stos:
            self.bledy.append(f"{self.plik.name}:{linia}: <{tag}> bez zamknięcia")
        for cel, linia in self.kotwice:
            if cel not in self.idy:
                self.bledy.append(f"{self.plik.name}:{linia}: odnośnik do nieistniejącego id={cel}")
        if not self.doctype:
            self.bledy.append(f"{self.plik.name}: brak <!DOCTYPE html>")
        if self.h1 != 1:
            self.bledy.append(f"{self.plik.name}: nagłówków <h1> jest {self.h1}, ma być jeden")
        if not self.tytul:
            self.bledy.append(f"{self.plik.name}: brak <title>")
        if not self.viewport:
            self.bledy.append(f"{self.plik.name}: brak meta viewport")


def sprawdz_css(plik: Path) -> list[str]:
    bledy = []
    tekst = plik.read_text(encoding="utf-8")
    if "@import" in tekst:
        bledy.append(f"{plik.name}: @import (style tylko w tym pliku)")
    for adres in re.findall(r"url\(\s*['\"]?([^'\")]+)", tekst):
        if adres.startswith(("http:", "https:", "//")):
            bledy.append(f"{plik.name}: zasób z innego serwera: {adres}")
        elif not adres.startswith("data:") and not (plik.parent / adres).is_file():
            bledy.append(f"{plik.name}: brak pliku: {adres}")
    return bledy


def sprawdz_js(plik: Path) -> list[str]:
    tekst = plik.read_text(encoding="utf-8")
    if re.search(r"https?://|\bfetch\(|XMLHttpRequest|document\.cookie|localStorage", tekst):
        return [f"{plik.name}: skrypt sięga do sieci albo zapisuje dane w przeglądarce"]
    return []


def main() -> int:
    bledy: list[str] = []
    strony = sorted(KORZEN.glob("*.html"))
    if not strony:
        bledy.append("brak plików *.html w katalogu strona/")
    for plik in strony:
        parser = Parser(plik)
        parser.feed(plik.read_text(encoding="utf-8"))
        parser.zakoncz()
        bledy += parser.bledy
    for plik in sorted(KORZEN.glob("*.css")):
        bledy += sprawdz_css(plik)
    for plik in sorted(KORZEN.glob("*.js")):
        bledy += sprawdz_js(plik)
    for plik in sorted(ZRZUTY.glob("*")):
        if plik.stat().st_size > MAKS_ZRZUT:
            bledy.append(f"docs/zrzuty/{plik.name}: {plik.stat().st_size // 1024} KB, limit 300 KB")
    cname = KORZEN / "CNAME"
    if not cname.is_file() or cname.read_text(encoding="utf-8").strip() != "eliczydlo.pl":
        bledy.append("CNAME musi zawierać eliczydlo.pl")
    for b in bledy:
        print(b)
    print(f"strony: {len(strony)}, błędy: {len(bledy)}")
    return 1 if bledy else 0


if __name__ == "__main__":
    sys.exit(main())
