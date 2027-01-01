"""Plik `okno.toml`: ustawienia tego komputera, nie firmy. Tu leżą skrót klawiszowy strony i motyw.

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
KLUCZ_MOTYWU = "motyw"
# Motyw trzyma się w pliku jako napis, bo moduł nie zna wyliczenia z pakietu.
MOTYWY = ("systemowy", "jasny", "ciemny")
_SEKCJA = "okno"
# Brak pliku albo klucza oznacza włączone skróty.
_DOMYSLNE_SKROTY = True
# Brak pliku albo klucza oznacza motyw według systemu.
_DOMYSLNY_MOTYW = "systemowy"

# Nagłówek tabeli `[sekcja]` albo tablicy `[[sekcja]]`; klucz w tablicy nie należy do `[okno]`
_NAGLOWEK = re.compile(r"^\s*\[\[?([^\]]+)\]\]?\s*(#.*)?$")


class BladOkna(ValueError):
    """Plik okna nie daje się odczytać albo ma klucz zły typu. Komunikat mówi, co jest nie tak."""


def _wczytaj_sekcje(plik: Path) -> dict[str, object]:
    """Tabela `[okno]` z pliku. Brak pliku to pusta tabela, a uszkodzony plik zgłasza `BladOkna`."""
    if not plik.exists():
        return {}
    try:
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as blad:
        raise BladOkna(f"nie da się odczytać jako TOML: {blad}") from blad
    sekcja: object = dane.get(_SEKCJA, {})
    if not isinstance(sekcja, dict):
        raise BladOkna(f"sekcja [{_SEKCJA}] nie jest tabelą")
    return sekcja


def wczytaj_skroty(plik: Path) -> bool:
    """Czyta `[okno] skroty`. Brak pliku albo klucza to włączone skróty."""
    wartosc: object = _wczytaj_sekcje(plik).get(KLUCZ_SKROTOW, _DOMYSLNE_SKROTY)
    if not isinstance(wartosc, bool):
        raise BladOkna(f"pole {KLUCZ_SKROTOW} nie jest wartością true albo false")
    return wartosc


def motyw_zapisany(plik: Path) -> str | None:
    """Motyw wpisany w `[okno]`, a None, gdy klucza nie ma. Nieznana wartość zgłasza `BladOkna`."""
    wartosc: object = _wczytaj_sekcje(plik).get(KLUCZ_MOTYWU)
    if wartosc is None:
        return None
    if not isinstance(wartosc, str) or wartosc not in MOTYWY:
        raise BladOkna(f"pole {KLUCZ_MOTYWU} nie jest jedną z wartości: {', '.join(MOTYWY)}")
    return wartosc


def wczytaj_motyw(plik: Path) -> str:
    """Czyta `[okno] motyw`: `systemowy`, `jasny` albo `ciemny`. Brak pliku albo klucza to `systemowy`."""
    wartosc = motyw_zapisany(plik)
    return _DOMYSLNY_MOTYW if wartosc is None else wartosc


def zapisz_skroty(plik: Path, wlaczone: bool) -> None:
    """Ustawia `[okno] skroty`, nie ruszając pozostałych kluczy, sekcji i komentarzy.

    Uszkodzony plik zgłasza `BladOkna` przed zapisem, więc nic nie zostaje nadpisane. Zapis idzie przez plik
    tymczasowy i `os.replace`, żeby przerwany zapis nie zostawił pliku ucietego w połowie.
    """
    linia = f"{KLUCZ_SKROTOW} = {'true' if wlaczone else 'false'}"
    _zapisz_klucz(plik, KLUCZ_SKROTOW, linia)


def zapisz_motyw(plik: Path, motyw: str) -> None:
    """Ustawia `[okno] motyw`, nie ruszając pozostałych kluczy, sekcji i komentarzy. Nieznany motyw to `ValueError`."""
    if motyw not in MOTYWY:
        raise ValueError(f"Motyw ma być jedną z wartości: {', '.join(MOTYWY)}, a jest {motyw!r}.")
    _zapisz_klucz(plik, KLUCZ_MOTYWU, f'{KLUCZ_MOTYWU} = "{motyw}"')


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
