"""Zależności schematów XSD i błędy dokumentów względem nich.

Schematy leżą w repozytorium, więc `import`, `include` i `redefine` rozwiązuje się lokalnie.
Zależność spoza podanych katalogów jest brakiem, a nie powodem do pobierania z sieci.
"""

from __future__ import annotations

import itertools
import warnings
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

XS = "{http://www.w3.org/2001/XMLSchema}"
ODWOLANIA = frozenset(f"{XS}{nazwa}" for nazwa in ("import", "include", "redefine"))
LIMIT_BLEDOW = 5


def zaleznosci(schemat: Path, katalogi: tuple[Path, ...]) -> tuple[frozenset[str], tuple[str, ...]]:
    """Nazwy plików użytych przez schemat (w tym jego samego) i nazwy zależności, których nie ma w `katalogi`."""
    uzyte: set[str] = {schemat.name}
    braki: set[str] = set()
    do_przejrzenia = [schemat]
    while do_przejrzenia:
        for adres in _adresy(do_przejrzenia.pop()):
            nazwa = _nazwa_pliku(adres)
            if nazwa in uzyte or nazwa in braki:
                continue
            sciezka = _znajdz(nazwa, katalogi)
            if sciezka is None:
                braki.add(nazwa)
            else:
                uzyte.add(nazwa)
                do_przejrzenia.append(sciezka)
    return frozenset(uzyte), tuple(sorted(braki))


def bledy_xsd(schemat: Path, katalogi: tuple[Path, ...], dokument: Path) -> tuple[str, ...]:
    """Błędy dokumentu względem schematu, najwyżej `LIMIT_BLEDOW`.

    Zależności schematu muszą leżeć w `katalogi`, inaczej `zaleznosci` już je zgłosi.
    """
    # Import dopiero tutaj: zależności bez walidacji działają też tam, gdzie xmlschema nie jest zainstalowane.
    import xmlschema

    try:
        drzewo = ElementTree.parse(dokument)
    except ElementTree.ParseError as blad:
        return (f"{blad} (-)",)
    with warnings.catch_warnings():
        # Adres spoza katalogów nie ma lokalnego pliku; xmlschema ma go odrzucić, a nie pobrać.
        warnings.simplefilter("error", xmlschema.XMLSchemaImportWarning)
        warnings.simplefilter("error", xmlschema.XMLSchemaIncludeWarning)
        try:
            walidator = xmlschema.XMLSchema(str(schemat), uri_mapper=_lokalny_adres(katalogi), allow="local")
        except (
            xmlschema.XMLSchemaException,
            xmlschema.XMLSchemaImportWarning,
            xmlschema.XMLSchemaIncludeWarning,
        ) as blad:
            raise ValueError(f"{schemat.name}: {blad}") from blad
    return tuple(
        f"{blad.reason or 'błąd walidacji'} ({blad.path or '-'})"
        for blad in itertools.islice(walidator.iter_errors(drzewo), LIMIT_BLEDOW)
    )


def _adresy(plik: Path) -> list[str]:
    try:
        korzen = ElementTree.parse(plik).getroot()
    except ElementTree.ParseError as blad:
        raise ValueError(f"{plik.name}: {blad}") from blad
    return [
        adres
        for wezel in korzen.iter()
        if wezel.tag in ODWOLANIA and (adres := wezel.get("schemaLocation"))
    ]


def _nazwa_pliku(adres: str) -> str:
    return unquote(PurePosixPath(urlsplit(adres).path).name)


def _bezpieczna(nazwa: str) -> bool:
    # Nazwa po odkodowaniu nie może wskazać innego katalogu niż podany.
    return nazwa not in ("", ".", "..") and "/" not in nazwa and "\\" not in nazwa


def _znajdz(nazwa: str, katalogi: tuple[Path, ...]) -> Path | None:
    if not _bezpieczna(nazwa):
        return None
    for katalog in katalogi:
        plik = katalog / nazwa
        if plik.is_file():
            return plik
    return None


def _lokalny_adres(katalogi: tuple[Path, ...]) -> Callable[[str], str]:
    def mapuj(adres: str) -> str:
        if urlsplit(adres).scheme in ("http", "https", "file"):
            plik = _znajdz(_nazwa_pliku(adres), katalogi)
            if plik is not None:
                return plik.resolve().as_uri()
        return adres

    return mapuj
