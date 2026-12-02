"""Sprawdzarka kotwicy makiet — czy pliki prezentacji GUI to nadal TE pliki.

    cd src && ./.venv/Scripts/python.exe scripts/sprawdz_makiety.py

Kod wyjścia: `0`, gdy każdy plik z manifestu istnieje i zgadza się co do
sumy SHA-256 oraz wymiarów, a w katalogu nie ma pliku PNG spoza manifestu.
Inaczej `1`.

## Po co to w ogóle jest

Makiety docelowego interfejsu leżą w
ale **nie w gicie** —
`.gitignore` blokuje `*.png` w całym repozytorium i robi wyjątek wyłącznie
dla. To świadoma reguła bezpieczeństwa danych, nie
przeoczenie, i ta sprawdzarka jej nie luzuje.

Skutkiem jest jednak to, że sesja rozmawiająca o „ekranie 06" nie ma
żadnego dowodu, że mówi o tym samym obrazie, co sesja poprzednia. Ustalenia
o sprzecznościach między makietami są warte
tyle, ile pewność, że opisany plik się nie zmienił. Dowodem jest manifest —
`00_MANIFEST.md` z sumą SHA-256 i wymiarami każdego pliku. Manifest wchodzi
do gita (`.md`), obrazy zostają poza nim, a ten skrypt spina jedno z drugim.

## Dlaczego to nie jest krok bramki

`bramka.py` musi przechodzić na świeżym klonie repozytorium. Tam obrazów
nie ma i nigdy nie będzie, więc sprawdzenie makiet padałoby zawsze — a
bramka, która jest czerwona z definicji, przestaje być bramką. To jest
narzędzie do uruchomienia świadomie: przed pracą nad interfejsem i po
każdym przegenerowaniu serii.

## Gdy plik faktycznie się zmienił

Skrypt nie poprawia manifestu i nie zna pojęcia „zaktualizuj sumy". Rozjazd
oznacza jedno z dwóch: albo obraz przegenerowano (wtedy manifest poprawia
ten, kto przegenerował, razem z datą i werdyktem odbioru), albo plik jest
inny, niż się komuś wydaje — i to jest właśnie ta wiadomość, dla której
skrypt powstał.
"""

from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

#: Korzeń repozytorium — `src/scripts/` w górę o dwa poziomy.
KATALOG_REPO = Path(__file__).resolve().parent.parent.parent

#: Katalog serii makiet. Jedyny katalog, którego ten skrypt dotyczy.
KATALOG_MAKIET = KATALOG_REPO / "docs" / "prezentacja-nowego-gui-2026-08-26"

#: Manifest z sumami. Leży obok obrazów i jako `.md` wchodzi do gita.
PLIK_MANIFESTU = KATALOG_MAKIET / "00_MANIFEST.md"

#: Wiersz tabeli głównej: `| plik | SZER×WYS | widok | sha | data | werdykt |`.
WIERSZ_GLOWNY = re.compile(
    r"\|\s*(?P<plik>\S+\.png)\s*"
    r"\|\s*(?P<szerokosc>\d+)×(?P<wysokosc>\d+)\s*"
    r"\|[^|]*"
    r"\|\s*(?P<suma>[0-9a-f]{64})\s*\|"
)

#: Wiersz tabeli plansz kontaktowych: `| plik | zakres | SZER×WYS | sha |`.
WIERSZ_PLANSZY = re.compile(
    r"\|\s*(?P<plik>\S+\.png)\s*"
    r"\|[^|]*"
    r"\|\s*(?P<szerokosc>\d+)×(?P<wysokosc>\d+)\s*"
    r"\|\s*(?P<suma>[0-9a-f]{64})\s*\|"
)

# Sygnatura pliku PNG.
SYGNATURA_PNG = b"\x89PNG\r\n\x1a\n"


def wczytaj_manifest(sciezka: Path) -> dict[str, tuple[int, int, str]]:
    """Zwraca `{nazwa pliku: (szerokość, wysokość, suma SHA-256)}`.

    Czyta obie tabele manifestu — ekrany i plansze kontaktowe — bo obie
    opisują pliki, które mają być niezmienne. Wiersz bez sumy SHA-256 jest
    po prostu pomijany: nagłówki i separatory tabel nie pasują do wzorca.
    """
    tekst = sciezka.read_text(encoding="utf-8")
    wpisy: dict[str, tuple[int, int, str]] = {}
    for wzorzec in (WIERSZ_GLOWNY, WIERSZ_PLANSZY):
        for dopasowanie in wzorzec.finditer(tekst):
            wpisy.setdefault(
                dopasowanie["plik"],
                (
                    int(dopasowanie["szerokosc"]),
                    int(dopasowanie["wysokosc"]),
                    dopasowanie["suma"],
                ),
            )
    return wpisy


def wymiary_png(sciezka: Path) -> tuple[int, int] | None:
    """Szerokość i wysokość z nagłówka IHDR albo `None`, gdy to nie PNG.

    Czyta 24 bajty zamiast całego pliku i nie wymaga biblioteki obrazów —
    wymiary siedzą w stałym miejscu tuż za sygnaturą.
    """
    naglowek = sciezka.read_bytes()[:24]
    if len(naglowek) < 24 or naglowek[:8] != SYGNATURA_PNG:
        return None
    szerokosc, wysokosc = struct.unpack(">II", naglowek[16:24])
    return szerokosc, wysokosc


def suma_pliku(sciezka: Path) -> str:
    """SHA-256 zawartości pliku, zapis szesnastkowy małymi literami."""
    return hashlib.sha256(sciezka.read_bytes()).hexdigest()


def sprawdz(katalog: Path = KATALOG_MAKIET, manifest: Path = PLIK_MANIFESTU) -> list[str]:
    """Zwraca listę zastrzeżeń. Pusta lista znaczy: kotwica trzyma."""
    if not manifest.is_file():
        return [f"brak manifestu: {manifest}"]
    if not katalog.is_dir():
        return [f"brak katalogu makiet: {katalog}"]

    wpisy = wczytaj_manifest(manifest)
    if not wpisy:
        return [f"manifest nie zawiera ani jednego wiersza z sumą: {manifest}"]

    zastrzezenia: list[str] = []
    na_dysku = {p.name for p in katalog.iterdir() if p.suffix.lower() == ".png"}

    for nazwa in sorted(na_dysku - set(wpisy)):
        zastrzezenia.append(f"{nazwa}: plik w katalogu, brak wpisu w manifescie")

    for nazwa, (szerokosc, wysokosc, suma_z_manifestu) in sorted(wpisy.items()):
        plik = katalog / nazwa
        if not plik.is_file():
            zastrzezenia.append(f"{nazwa}: wpis w manifescie, brak pliku")
            continue

        suma = suma_pliku(plik)
        if suma != suma_z_manifestu:
            zastrzezenia.append(
                f"{nazwa}: inna zawartość — manifest {suma_z_manifestu[:12]}…, "
                f"plik {suma[:12]}…"
            )

        wymiary = wymiary_png(plik)
        if wymiary is None:
            zastrzezenia.append(f"{nazwa}: to nie jest plik PNG")
        elif wymiary != (szerokosc, wysokosc):
            zastrzezenia.append(
                f"{nazwa}: inne wymiary — manifest {szerokosc}×{wysokosc}, "
                f"plik {wymiary[0]}×{wymiary[1]}"
            )

    return zastrzezenia


def uruchom() -> int:
    """Drukuje wynik sprawdzenia i zwraca kod wyjścia procesu."""
    print(f"=== kotwica makiet: {KATALOG_MAKIET} ===")
    zastrzezenia = sprawdz()

    if not zastrzezenia:
        wpisy = wczytaj_manifest(PLIK_MANIFESTU)
        print(f"OK — {len(wpisy)} plik(ów) zgodnych co do sumy SHA-256 i wymiarów.")
        return 0

    for zastrzezenie in zastrzezenia:
        print(f"  ROZJAZD  {zastrzezenie}")
    print(f"\nKotwica NIE trzyma — {len(zastrzezenia)} zastrzeżeń(ia).")
    print("Manifestu nie poprawia ten skrypt. Patrz docstring modułu.")
    return 1


if __name__ == "__main__":
    raise SystemExit(uruchom())
