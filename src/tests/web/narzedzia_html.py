"""Wyciąganie danych ze stron w testach: tabele i tekst widoczny.

Test ekranu porównuje to, co STRONA pokazała, z wynikiem tej samej funkcji
`klienci.polecenia.*` — wartości oczekiwane budujesz w teście z wyniku
adaptera (tymi samymi `web.formaty`), a stąd bierzesz wartości faktyczne.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser


class _Zbieracz(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tabele: list[list[list[str]]] = []
        self._wiersz: list[str] | None = None
        self._komorka: list[str] | None = None
        self.tekst: list[str] = []
        self._pomin = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._pomin += 1
        elif tag == "table":
            self.tabele.append([])
        elif tag == "tr" and self.tabele:
            self._wiersz = []
        elif tag in {"td", "th"} and self._wiersz is not None:
            self._komorka = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._pomin -= 1
        elif tag in {"td", "th"} and self._komorka is not None and self._wiersz is not None:
            self._wiersz.append(_zwin("".join(self._komorka)))
            self._komorka = None
        elif tag == "tr" and self._wiersz is not None:
            self.tabele[-1].append(self._wiersz)
            self._wiersz = None

    def handle_data(self, data: str) -> None:
        if self._pomin:
            return
        self.tekst.append(data)
        if self._komorka is not None:
            self._komorka.append(data)


def _zwin(tekst: str) -> str:
    # Wąska twarda spacja (U+202F) to separator tysięcy w kwotach strony
    # (`web.formaty.kwota`) — część napisu, nie odstęp do zwinięcia.
    return re.sub(r"[^\S\u202f]+", " ", tekst).strip()


def _zbierz(html: str) -> _Zbieracz:
    zbieracz = _Zbieracz()
    zbieracz.feed(html)
    zbieracz.close()
    return zbieracz


def tabele(html: str) -> list[list[list[str]]]:
    """Wszystkie tabele strony: tabela → wiersz → komórki (tekst, spacje
    zwinięte). Wiersz nagłówka (`th`) jest pierwszym wierszem tabeli."""
    return _zbierz(html).tabele


def tekst_widoczny(html: str) -> str:
    """Tekst strony bez znaczników, skryptów i stylów, spacje zwinięte."""
    return _zwin(" ".join(_zbierz(html).tekst))
