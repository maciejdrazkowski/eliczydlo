"""Pliki niekodowe pakietu w programie spakowanym dla okna: skąd je wziąć i czy są w `dist`.

Jedno źródło prawdy to `[tool.setuptools.package-data]` z `pyproject.toml`.
Z niego plik `.spec` buduje listę danych dla PyInstallera, a ten sam moduł
po budowie sprawdza, czy każdy z tych plików leży w katalogu `dist`. Kontrola
wzorowana na `scripts/sprawdz_manifest_wydania.py`, który to samo robi dla
koła. Bez niej brak pliku wychodziłby u użytkownika (`FileNotFoundError` przy
pierwszej migracji albo pierwszym eksporcie), a nie na budowie.

Okno nie potrzebuje szablonów i statyki strony, więc wzorce z `web/` są tu
pominięte; reszta wpisów obowiązuje bez wyjątków.

Użycie po budowie: `python dane_pakietu.py <katalog_src> <katalog_dist>`.
Kod wyjścia 1, gdy brakuje pliku danych, pliku wykonywalnego albo wtyczki SVG Qt."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

NAZWA_PAKIETU = "eliczydlo"

#: Prefiksy wzorców `package-data` (względem katalogu pakietu), których okno
#: nie czyta: szablony i statyka strony.
PREFIKSY_POMINIETE = ("web/",)

#: Pliki wykonywalne, które muszą leżeć w korzeniu `dist` (bez rozszerzenia).
DOMYSLNA_NAZWA_CLI = "eliczydlo"
DOMYSLNA_NAZWA_OKNA = "eliczydlo-okno"
DOMYSLNA_NAZWA_OKNA_DOTYCHCZASOWEGO = "eliczydlo-okno-dotychczasowe"

#: Wtyczka formatu SVG Qt. Strzałki pól liczbowych i szewrony są plikami `.svg`
#: wczytywanymi przez arkusz (`image: url(...)`), a Qt czyta je tylko przez tę
#: wtyczkę. Bez niej strzałka znika bez błędu, więc brak w `dist` to błąd budowy.
#: Miejsce wtyczki zależy od układu PyInstallera, stąd szukanie po nazwie.
WTYCZKA_SVG = "imageformats/qsvg.dll"

#: Liczba plików spoza pakietu danych, których kontrola wymaga: trzy `.exe` i wtyczka SVG.
LICZBA_WYMAGANYCH_SPOZA_DANYCH = 4


class DanePakietuError(RuntimeError):
    """Wzorzec `package-data` nie pasuje do żadnego pliku albo brak sekcji."""


def wzorce_okna(katalog_src: Path) -> list[str]:
    """Wzorce `package-data` pakietu potrzebne oknu, w kolejności z pliku."""
    with (katalog_src / "pyproject.toml").open("rb") as f:
        dane = tomllib.load(f)
    try:
        wzorce = dane["tool"]["setuptools"]["package-data"][NAZWA_PAKIETU]
    except KeyError as e:
        raise DanePakietuError(
            f"pyproject.toml nie ma [tool.setuptools.package-data].{NAZWA_PAKIETU}"
        ) from e
    return [w for w in wzorce if not w.startswith(PREFIKSY_POMINIETE)]


def pliki_okna(katalog_src: Path) -> list[str]:
    """Ścieżki plików danych okna względem katalogu pakietu (`/` zawsze).

    Wzorzec bez trafienia jest błędem: nieaktualny wpis w `package-data`
    albo literówka nie mogą przejść po cichu, bo kontrola kompletności
    nie miałaby wtedy czego sprawdzać."""
    katalog_pakietu = katalog_src / NAZWA_PAKIETU
    wynik: set[str] = set()
    for wzorzec in wzorce_okna(katalog_src):
        trafienia = [p for p in katalog_pakietu.glob(wzorzec) if p.is_file()]
        if not trafienia:
            raise DanePakietuError(
                f"Wzorzec package-data {wzorzec!r} nie pasuje do żadnego pliku "
                f"w {katalog_pakietu}"
            )
        wynik.update(p.relative_to(katalog_pakietu).as_posix() for p in trafienia)
    return sorted(wynik)


def dane_dla_spec(katalog_src: Path) -> list[tuple[str, str]]:
    """Lista `(plik źródłowy, katalog docelowy w `dist`)` dla `Analysis(datas=...)`.

    Katalog docelowy powtarza układ pakietu (`eliczydlo/core/migrations`),
    więc `Path(__file__).parent / "migrations"` wskazuje te same pliki co w
    drzewie źródeł."""
    katalog_pakietu = katalog_src / NAZWA_PAKIETU
    wynik: list[tuple[str, str]] = []
    for sciezka in pliki_okna(katalog_src):
        rodzic = Path(sciezka).parent.as_posix()
        cel = NAZWA_PAKIETU if rodzic == "." else f"{NAZWA_PAKIETU}/{rodzic}"
        wynik.append((str(katalog_pakietu / sciezka), cel))
    return wynik


def katalog_danych_dist(katalog_dist: Path) -> Path:
    """Gdzie PyInstaller (6.x) kładzie dane: `_internal`, a przy
    `contents_directory='.'` sam korzeń."""
    wewnetrzny = katalog_dist / "_internal"
    return wewnetrzny if wewnetrzny.is_dir() else katalog_dist


def brakujace_w_dist(
    katalog_src: Path,
    katalog_dist: Path,
    *,
    nazwa_cli: str = DOMYSLNA_NAZWA_CLI,
    nazwa_okna: str = DOMYSLNA_NAZWA_OKNA,
    nazwa_okna_dotychczasowego: str = DOMYSLNA_NAZWA_OKNA_DOTYCHCZASOWEGO,
) -> list[str]:
    """Pliki wymagane, których nie ma w `dist`: dane pakietu, trzy `.exe` i wtyczka SVG."""
    brakujace: list[str] = []
    for nazwa in (nazwa_cli, nazwa_okna, nazwa_okna_dotychczasowego):
        plik = f"{nazwa}.exe"
        if not (katalog_dist / plik).is_file():
            brakujace.append(plik)
    if not any(p.parent.name == "imageformats" for p in katalog_dist.rglob("qsvg.dll")):
        brakujace.append(WTYCZKA_SVG)
    korzen_danych = katalog_danych_dist(katalog_dist)
    for sciezka in pliki_okna(katalog_src):
        if not (korzen_danych / NAZWA_PAKIETU / sciezka).is_file():
            brakujace.append(f"{NAZWA_PAKIETU}/{sciezka}")
    return brakujace


def uruchom(argumenty: list[str]) -> int:
    if len(argumenty) != 2:
        print("Użycie: dane_pakietu.py <katalog_src> <katalog_dist>", file=sys.stderr)
        return 2
    katalog_src, katalog_dist = Path(argumenty[0]), Path(argumenty[1])
    if not katalog_dist.is_dir():
        print(f"Brak katalogu dist: {katalog_dist}", file=sys.stderr)
        return 2
    wymagane = len(pliki_okna(katalog_src)) + LICZBA_WYMAGANYCH_SPOZA_DANYCH
    brakujace = brakujace_w_dist(katalog_src, katalog_dist)
    if brakujace:
        print(f"BRAKUJE {len(brakujace)} z {wymagane} wymaganych plików w {katalog_dist}:")
        for sciezka in brakujace:
            print(f"  {sciezka}")
        return 1
    print(f"Komplet: {wymagane} z {wymagane} wymaganych plików w {katalog_dist}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(uruchom(sys.argv[1:]))
