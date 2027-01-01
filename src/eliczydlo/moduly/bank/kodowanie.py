"""Zamiana bajtów pliku z banku na tekst. Banki wysyłają pliki w kilku kodowaniach, więc próbujemy je po kolei."""

from __future__ import annotations

# Kolejność ma znaczenie: plik UTF-8 z BOM-em i zwykły UTF-8 odczytuje pierwszy wariant, a pliki Windows w cp1250
# nie przejdą przez UTF-8, bo polskie litery tam mają bajty, których UTF-8 nie przyjmuje.
KODOWANIA: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1250", "iso-8859-2")


def odkoduj(tresc: bytes) -> str:
    for kodowanie in KODOWANIA[:-1]:
        try:
            return tresc.decode(kodowanie)
        except UnicodeDecodeError:
            continue
    # iso-8859-2 przyjmuje każdy bajt, więc ostatni wariant nie zgłasza błędu i nie potrzeba tu odmowy.
    return tresc.decode(KODOWANIA[-1])
