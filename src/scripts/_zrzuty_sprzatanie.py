"""Sprzątanie katalogu zrzutów po udanym biegu.

Katalog wyjściowy to pierwszy argument skryptu, więc może zawierać PNG spoza
tego biegu: zrzuty stron, zrzuty zdalne i pliki wybrane ręcznie. Kasowanie
po samym `*.png` usunęłoby je bezpowrotnie. Plik jest kasowany tylko wtedy,
gdy nosi nazwę zapisywaną przez ten skrypt (przedrostek albo nazwa z listy
okien) i bieg go nie zapisał.

Moduł nie importuje Qt, więc da się go testować w pytest bez biegu zrzutów
(patrz `tests/test_scripts_zrzuty_sprzatanie.py`).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


def usun_nieaktualne(
    katalog: Path,
    nazwy_z_biegu: Iterable[str],
    przedrostki: tuple[str, ...],
    nazwy_okien: frozenset[str] = frozenset(),
) -> list[str]:
    """Kasuje z `katalog` PNG, których bieg nie zapisał, a które nosi nazwę tego skryptu.

    `przedrostki` to początki nazw zapisywanych przez skrypt, `nazwy_okien` to pełne
    nazwy bez `.png`. Zwraca posortowaną listę nazw usuniętych plików."""
    aktualne = set(nazwy_z_biegu)
    usuniete: list[str] = []
    for plik in sorted(katalog.glob("*.png")):
        if plik.name in aktualne or not _nazwa_skryptu(plik.name, przedrostki, nazwy_okien):
            continue
        plik.unlink()
        usuniete.append(plik.name)
    return usuniete


def _nazwa_skryptu(nazwa: str, przedrostki: tuple[str, ...], nazwy_okien: frozenset[str]) -> bool:
    return nazwa.startswith(przedrostki) or nazwa.removesuffix(".png") in nazwy_okien
