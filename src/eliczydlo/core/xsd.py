"""Walidator XSD — wspólny dla FA(3), JPK_V7M, JPK_PKPiR, UPO.

Reguła strategii testowania: XML niewalidujący się
nigdy nie wychodzi z programu — ten moduł to jedyna brama.

Rozwiązywanie importów/include'ów schem wyłącznie lokalnie (bez sieci) —
uzasadnienie wyboru `uri_mapper=` zamiast `locations=`/`base_url=` opisane
w `eliczydlo/core/schematy_xsd/README.md` (schemy przeniesione tam z
`src/tests/xsd/` zadaniem, poza pakietem `setuptools` nigdy ich
nie pakował).
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import xmlschema


@dataclass
class WynikWalidacji:
    ok: bool
    bledy: list[str] = field(default_factory=list)


def _lokalny_uri_mapper(katalog: Path) -> Callable[[str], str]:
    """Buduje funkcję mapującą zdalny adres `http(s)://.../<plik>.xsd` na
    lokalny plik w `katalog`, o ile plik o takiej samej nazwie tam
    istnieje. Adresy bez lokalnego odpowiednika (np. inny katalog xsd
    w produkcji, bez dociągniętych zależności) przechodzą bez zmian —
    zachowanie identyczne jak przed wprowadzeniem tej funkcji."""

    def mapuj(uri: str) -> str:
        if uri.startswith("http://") or uri.startswith("https://"):
            # Adresy schematów PIT mają nawiasy zapisane jako %28/%29
            # a pliki leżą jako `PIT_B(23)…`:
            # bez dekodowania mapa nie trafiała i walidacja szła do sieci.
            nazwa_pliku = unquote(urlsplit(uri).path.rsplit("/", 1)[-1])
            # Po dekodowaniu nazwa nie może wychodzić z katalogu (`%2F..%2F`, `%5C`).
            if "/" in nazwa_pliku or "\\" in nazwa_pliku or ".." in nazwa_pliku:
                return uri
            lokalny_plik = katalog / nazwa_pliku
            if lokalny_plik.is_file() and lokalny_plik.resolve().parent == katalog.resolve():
                return lokalny_plik.resolve().as_uri()
        return uri

    return mapuj


# Strona (eliczydlo-web.service) ma MemoryMax=256M i MemorySwapMax=0. Cache trzyma skompilowane schematy
# do restartu procesu, więc ogranicza je do kilku: partia FA(3) kompiluje swój schemat raz, a nieużywane wypadają.
@functools.lru_cache(maxsize=4)
def _schema(sciezka: Path) -> xmlschema.XMLSchema:
    """Skompilowana schema dla rozwiązanej ścieżki `sciezka`.

    Testy, które podmieniają plik pod tą samą ścieżką, muszą wywołać `_schema.cache_clear()`."""
    return xmlschema.XMLSchema(
        str(sciezka),
        uri_mapper=_lokalny_uri_mapper(sciezka.parent),
    )


class WalidatorXSD:
    """Cienka nakładka na `xmlschema.XMLSchema` dla jednej schemy."""

    def __init__(self, sciezka_xsd: Path):
        self.sciezka_xsd = sciezka_xsd
        self._schema = _schema(Path(sciezka_xsd).resolve())

    @property
    def target_namespace(self) -> str:
        return self._schema.target_namespace

    def waliduj(self, xml: str | bytes | Path) -> WynikWalidacji:
        bledy = [
            str(blad) for blad in self._schema.iter_errors(xml)
        ]
        return WynikWalidacji(ok=not bledy, bledy=bledy)

    def waliduj_lub_wyjatek(self, xml: str | bytes | Path) -> None:
        """Rzuca `xmlschema.XMLSchemaValidationError` przy pierwszym
        błędzie — wygodne w ścieżce "wysyłka", gdzie niewalidujący XML
        ma zatrzymać program, a nie tylko wypisać raport."""
        self._schema.validate(xml)
