"""Układ strony: dolny pasek telefonu.

Menu (pozycje i zakładki) składa `ekrany.menu_dla` z `uslugi.nawigacja`, tą samą tabelą co okno.
Tu jest tylko to, czego okno nie ma: cztery skróty dolnego paska telefonu z ikonami z arkusza
`static/ikony.svg` i przycisk „Więcej”, który otwiera pełne menu. Menu tekstowe nie ma ikon.
Szablon niczego nie wybiera ani nie liczy (reguła 16).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.web.ekrany import PozycjaMenuStrony

#: Klucz pozycji menu (`uslugi.nawigacja.MENU`) → identyfikator `<symbol>` w `static/ikony.svg`.
#: Istnienie symboli pilnuje `tests/web/test_statyki.py`.
SKROTY: tuple[tuple[str, str, str], ...] = (
    ("miesiac", "Miesiąc", "pulpit"),
    ("sprzedaz", "Sprzedaż", "faktura-sprzedaz"),
    ("zakupy", "Zakupy", "faktura-zakup"),
    ("bank", "Bank", "bank"),
)


@dataclass(frozen=True)
class Skrot:
    """Jedna pozycja dolnego paska telefonu."""

    etykieta: str
    sciezka: str
    ikona: str
    aktywna: bool


def dolny_pasek(menu: Iterable[PozycjaMenuStrony]) -> tuple[tuple[Skrot, ...], bool]:
    """Skróty dolnego paska z menu podmiotu i flaga „Więcej” aktywne (bieżąca pozycja nie jest żadnym skrótem).

    Skrót, którego pozycji nie ma w menu podmiotu, znika z paska."""
    pozycje = {pozycja.klucz: pozycja for pozycja in menu}
    skroty = tuple(
        Skrot(etykieta, pozycje[klucz].sciezka, ikona, pozycje[klucz].aktywna)
        for klucz, etykieta, ikona in SKROTY
        if klucz in pozycje
    )
    wiecej = not any(skrot.aktywna for skrot in skroty)
    return skroty, wiecej
