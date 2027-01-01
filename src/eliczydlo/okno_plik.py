"""Plik `okno.toml`: ustawienia tego komputera, nie firmy. Tu leży skrót klawiszowy strony.

Moduł jest czysto stdlib, bo ramka okna uruchamia się jako skrypt i nie widzi pakietu. Błędy zgłasza jako
`BladOkna`, a wołający zamienia je na odmowę ze ścieżką pliku.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

PLIK_OKNA = "okno.toml"
KLUCZ_SKROTOW = "skroty"
_SEKCJA = "okno"
# Brak pliku albo klucza oznacza włączone skróty, jak w opisie FH
_DOMYSLNE_SKROTY = True

# Nagłówek tabeli `[sekcja]` albo tablicy `[[sekcja]]`; klucz w tablicy nie należy do `[okno]`
_NAGLOWEK = re.compile(r"^\s*\[\[?([^\]]+)\]\]?\s*(#.*)?$")


class BladOkna(ValueError):
    """Plik okna nie daje się odczytać albo ma klucz zły typu. Komunikat mówi, co jest nie tak."""


def wczytaj_skroty(plik: Path) -> bool:
    """Czyta `[okno] skroty`. Brak pliku albo klucza to włączone skróty."""
    if not plik.exists():
        return _DOMYSLNE_SKROTY
    try:
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as blad:
        raise BladOkna(f"nie da się odczytać jako TOML: {blad}") from blad
    sekcja: object = dane.get(_SEKCJA, {})
    if not isinstance(sekcja, dict):
        raise BladOkna(f"sekcja [{_SEKCJA}] nie jest tabelą")
    wartosc: object = sekcja.get(KLUCZ_SKROTOW, _DOMYSLNE_SKROTY)
    if not isinstance(wartosc, bool):
        raise BladOkna(f"pole {KLUCZ_SKROTOW} nie jest wartością true albo false")
    return wartosc


def zapisz_skroty(plik: Path, wlaczone: bool) -> None:
    """Ustawia `[okno] skroty`, nie ruszając pozostałych kluczy, sekcji i komentarzy.

    Uszkodzony plik zgłasza `BladOkna` przed zapisem, więc nic nie zostaje nadpisane. Zapis idzie przez plik
    tymczasowy i `os.replace`, żeby przerwany zapis nie zostawił pliku ucietego w połowie.
    """
    linia = f"{KLUCZ_SKROTOW} = {'true' if wlaczone else 'false'}"
    _zapisz_klucz(plik, KLUCZ_SKROTOW, linia)


def zapisz_ostatnia(plik: Path, nip: str) -> None:
    """Ustawia `[okno] ostatnia` na NIP firmy otwartej ostatnio. Reszta pliku, sekcje i komentarze zostają."""
    if not nip.isdigit():
        raise ValueError(f"NIP w okno.toml ma być cyfrowy, a jest {nip!r}.")
    _zapisz_klucz(plik, "ostatnia", f'ostatnia = "{nip}"')


def _zapisz_klucz(plik: Path, klucz: str, linia: str) -> None:
    # Uszkodzony plik zgłasza BladOkna przed zapisem, więc nic nie zostaje nadpisane. Zapis idzie przez
    # plik tymczasowy i os.replace, żeby przerwany zapis nie zostawił pliku ucietego w połowie.
    wczytaj_skroty(plik)
    tekst = plik.read_text(encoding="utf-8") if plik.exists() else ""
    nowy = _ustaw_klucz(tekst, klucz, linia)
    plik.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = plik.with_name(plik.name + ".tmp")
    tymczasowy.write_text(nowy, encoding="utf-8", newline="\n")
    os.replace(tymczasowy, plik)


def _ustaw_klucz(tekst: str, klucz: str, linia: str) -> str:
    klucz_wzor = re.compile(rf"^\s*{re.escape(klucz)}\s*=")
    linie = tekst.splitlines()
    w_sekcji = False
    for indeks, tresc in enumerate(linie):
        naglowek = _NAGLOWEK.match(tresc)
        if naglowek is not None:
            w_sekcji = naglowek.group(1).strip() == _SEKCJA
            continue
        if w_sekcji and klucz_wzor.match(tresc) is not None:
            linie[indeks] = linia
            return "\n".join(linie) + "\n"
    for indeks, tresc in enumerate(linie):
        naglowek = _NAGLOWEK.match(tresc)
        if naglowek is not None and naglowek.group(1).strip() == _SEKCJA:
            linie.insert(indeks + 1, linia)
            return "\n".join(linie) + "\n"
    # Brak sekcji `[okno]`: dopisujemy ją na końcu, a istniejący tekst zostaje bez zmian
    przerwa = "" if tekst == "" or tekst.endswith("\n") else "\n"
    return f"{tekst}{przerwa}[{_SEKCJA}]\n{linia}\n"
