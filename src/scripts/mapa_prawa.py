"""Mapa prawa: które miejsca w programie powołują jednostkę aktu i skąd doradca bierze jednostki.

Mapa nie ma własnej listy przepisów. Zbiera podstawy, które już leżą w danych (`przepisy/dane/`), w regułach
(`moduly/*/reguly*.py` i `podstawy*.py`) oraz w kartach i sposobach doradcy. Niczego nie zapisuje.

Polecenia, uruchamiane z `PYTHONPATH=src`:
- `--artykul AKT NUMER` wypisuje, co zależy od numeru jednostki, w grupach rodzajów.
- `--akt AKT` wypisuje jednostki aktu z miejscami.
- `--sporne` wypisuje wyjścia kart o pewności SPORNE i sposoby o werdykcie SPORNE z sygnaturami.
- `--ustawa AKT` wypisuje raport o ustawie zmieniającej z tekstu zapisanego w katalogu `ELICZYDLO_AKTY_ELI`.
- `--sprawdz` kończy się kodem 1, gdy wpis mapy wskazuje akt spoza `przepisy/akty.toml`, gdy tekst `moduly/**/*.py`
  powołuje jednostkę, której nie ma w `Podstawa` tego modułu ani w jego danych, albo gdy wpis z
  `mapa_pominiete.toml` nie ma powodu albo nie ma już jednostki w pliku.
"""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import tokenize
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from _jednostki import podstawy_danych, podstawy_regul
from eliczydlo.moduly.doradca import karty, sposoby
from eliczydlo.moduly.doradca.dane_karty import Pewnosc, PodstawaKarty
from eliczydlo.moduly.doradca.dane_sposoby import Werdykt
from eliczydlo.moduly.doradca.zmiany import wczytaj_zmiany
from eliczydlo.silnik.podstawa import Podstawa

PAKIET = Path(__file__).resolve().parents[1] / "eliczydlo"
MAPA_POMINIETE = Path(__file__).resolve().with_name("mapa_pominiete.toml")
# Ta sama zmienna co w `akty_eli.py`: korzeń katalogu tekstów aktów, z którego czyta się zapisany tekst ustawy.
ZMIENNA_KATALOGU = "ELICZYDLO_AKTY_ELI"

# Numer artykułu albo paragrafu bez ustępów i punktów. Numer kończy spacja albo koniec tekstu,
# więc „art. 27” nie łapie „art. 27b”.
_NUMER_JEDNOSTKI = re.compile(r"(?:art\. |§ )\d+[a-ząćęłńóśźż]*(?=\s|$)")
# Powołanie w tekście. Każdy numer ma własny „art.” albo „§”, więc „art. 5 i 6” daje tylko 5.
_WZMIANKA = re.compile(r"(?<!\w)(?:art\. |§ )\d+[a-ząćęłńóśźż]*")


class RodzajMiejsca(StrEnum):
    WARTOSC = "WARTOSC"
    REGULA = "REGULA"
    KARTA = "KARTA"
    SPOSOB = "SPOSOB"
    OSTRZEZENIE = "OSTRZEZENIE"
    ZMIANA = "ZMIANA"


@dataclass(frozen=True, slots=True)
class Miejsce:
    rodzaj: RodzajMiejsca
    nazwa: str
    eli: str
    jednostka: str


@dataclass(frozen=True, slots=True)
class Pominiete:
    """Wpis `mapa_pominiete.toml`: powołanie w pliku modułu, którego kontrola nie ma łapać, z powodem."""

    plik: str
    jednostka: str
    powod: str


def numer_jednostki(jednostka: str) -> str | None:
    """Numer artykułu albo paragrafu z zapisu jednostki. „art. 22 ust. 1” daje „art. 22”, a „pkt 2” daje None."""
    dopasowanie = _NUMER_JEDNOSTKI.match(jednostka)
    return None if dopasowanie is None else dopasowanie.group(0)


def _klucz_jednostki(jednostka: str) -> str:
    return numer_jednostki(jednostka) or jednostka


def _miejsce(rodzaj: RodzajMiejsca, nazwa: str, podstawa: PodstawaKarty) -> Miejsce:
    return Miejsce(rodzaj, nazwa, podstawa.podstawa.eli, podstawa.podstawa.jednostka)


def _doradca() -> tuple[Miejsce, ...]:
    """Karty, ostrzeżenia, sposoby i zmiany w prawie doradcy. Karta i jej ostrzeżenia niosą kod karty, sposób i zmiana niosą swój kod."""
    wynik: list[Miejsce] = []
    for karta in karty.katalog():
        podstawy_karty = (*karta.najpierw.podstawy, *(p for wyjscie in karta.wyjscia for p in wyjscie.podstawy))
        wynik.extend(_miejsce(RodzajMiejsca.KARTA, karta.kod, p) for p in podstawy_karty)
        for ostrzezenie in (*karta.poza_skala, *karta.mity):
            wynik.extend(_miejsce(RodzajMiejsca.OSTRZEZENIE, karta.kod, p) for p in ostrzezenie.podstawy)
    for sposob in sposoby.katalog():
        wynik.extend(_miejsce(RodzajMiejsca.SPOSOB, sposob.kod, p) for p in sposob.podstawy)
    for zmiana in wczytaj_zmiany().zmiany:
        wynik.extend(Miejsce(RodzajMiejsca.ZMIANA, zmiana.kod, p.eli, p.jednostka) for p in zmiana.podstawy)
    return tuple(wynik)


def wszystkie_miejsca(katalog: Path) -> tuple[Miejsce, ...]:
    """Wszystkie miejsca z podstawami: wartości z danych, reguły z modułów pod `katalog` i doradca.

    `katalog` to pakiet `eliczydlo`, tak jak w `akty_eli.py`.
    """
    return (
        *(Miejsce(RodzajMiejsca.WARTOSC, klucz, p.eli, p.jednostka) for klucz, p in podstawy_danych(katalog)),
        *(Miejsce(RodzajMiejsca.REGULA, klucz, p.eli, p.jednostka) for klucz, p in podstawy_regul(katalog)),
        *_doradca(),
    )


def miejsca(eli: str, numer: str, wszystkie: tuple[Miejsce, ...]) -> tuple[Miejsce, ...]:
    """Miejsca, które powołują ten numer w akcie `eli`. Inny akt albo inny numer się nie liczy."""
    return tuple(m for m in wszystkie if m.eli == eli and numer_jednostki(m.jednostka) == numer)


def podstawy_doradcy() -> tuple[tuple[str, Podstawa], ...]:
    """Podstawy kart, ostrzeżeń i sposobów doradcy dla `akty_eli.py brzmienia`. Klucz to rodzaj i nazwa miejsca."""
    return tuple((f"{m.rodzaj.value} {m.nazwa}", Podstawa(eli=m.eli, jednostka=m.jednostka)) for m in _doradca())


def wykaz_eli(katalog: Path) -> frozenset[str]:
    """Akty z `przepisy/akty.toml`. Każde eli z podstawy musi tu być."""
    with (katalog / "przepisy" / "akty.toml").open("rb") as plik:
        dane = tomllib.load(plik)
    return frozenset(str(wpis["eli"]) for wpis in dane.get("akt", []))


def wczytaj_pominiete(sciezka: Path) -> tuple[Pominiete, ...]:
    """Wpisy `[[pominiete]]`. Pusty plik to brak wpisów, a brak pola `powod` zostawia powód pusty."""
    with sciezka.open("rb") as plik:
        dane = tomllib.load(plik)
    return tuple(
        Pominiete(plik=str(wpis["plik"]), jednostka=str(wpis["jednostka"]), powod=str(wpis.get("powod", "")))
        for wpis in dane.get("pominiete", [])
    )


def bledy_miejsc(wszystkie: tuple[Miejsce, ...], akty: frozenset[str]) -> tuple[str, ...]:
    """Wpisy mapy, których akt nie jest w `przepisy/akty.toml`. Taki wpis nie ma czego sprawdzić w tekście."""
    return tuple(
        f"{m.rodzaj.value} {m.nazwa}: akt {m.eli} nie jest w przepisy/akty.toml, wpis mapy bez aktu ({m.jednostka})"
        for m in wszystkie
        if m.eli not in akty
    )


def bledy_wzmianek(katalog: Path, pominiete: tuple[Pominiete, ...]) -> tuple[str, ...]:
    """Powołania w `moduly/**/*.py` bez `Podstawa` modułu oraz wpisy `pominiete`, które nie mają powodu albo pliku."""
    moduly = katalog / "moduly"
    dozwolone = _dozwolone(katalog)
    bledy: list[str] = []
    for plik in sorted(moduly.glob("**/*.py")):
        wzgledny = plik.relative_to(moduly).as_posix()
        modul = wzgledny.split("/")[0] if "/" in wzgledny else ""
        for linia, numer in _wzmianki(plik):
            if numer in dozwolone.get(modul, frozenset()):
                continue
            if any(p.plik == wzgledny and numer_jednostki(p.jednostka) == numer for p in pominiete):
                continue
            bledy.append(f"{wzgledny}:{linia}: {numer} nie ma Podstawy w module {modul or '(poza modułami)'}")
    for p in pominiete:
        if not p.powod.strip():
            bledy.append(f"{p.plik}: {p.jednostka} w mapa_pominiete.toml bez powodu")
        numer = numer_jednostki(p.jednostka)
        if numer is None or numer not in _numery_w_pliku(moduly / p.plik):
            bledy.append(f"{p.plik}: {p.jednostka} w mapa_pominiete.toml nie ma już w pliku")
    return tuple(bledy)


def _dozwolone(katalog: Path) -> dict[str, frozenset[str]]:
    """Numery jednostek, które moduł ma w podstawach: stałe z jego katalogu i dane z przedrostkiem jego nazwy."""
    zebrane: dict[str, set[str]] = {}

    def dodaj(modul: str, jednostka: str) -> None:
        numer = numer_jednostki(jednostka)
        if numer is not None:
            zebrane.setdefault(modul, set()).add(numer)

    for klucz, podstawa in podstawy_regul(katalog):
        # Klucz stałej to `moduly/<modul>/plik.py:NAZWA`. Stary rejestr ma klucz bez dwukropka.
        czesci = klucz.partition(":")[0].split("/")
        if ":" in klucz and len(czesci) == 3 and czesci[0] == "moduly":
            dodaj(czesci[1], podstawa.jednostka)
    for klucz, podstawa in podstawy_danych(katalog):
        dodaj(klucz.split(".")[0], podstawa.jednostka)
    return {modul: frozenset(numery) for modul, numery in zebrane.items()}


def _numery_w_pliku(plik: Path) -> frozenset[str]:
    if not plik.is_file():
        return frozenset()
    return frozenset(numer for _, numer in _wzmianki(plik))


def _wzmianki(plik: Path) -> tuple[tuple[int, str], ...]:
    """Powołania w komentarzach i docstringach pliku z numerem linii. Stałe napisowe w kodzie się nie liczą."""
    zrodlo = plik.read_text(encoding="utf-8")
    wiersze = [*_komentarze(zrodlo), *_docstringi(ast.parse(zrodlo, filename=str(plik)))]
    return tuple((linia, m.group(0)) for linia, tekst in wiersze for m in _WZMIANKA.finditer(tekst))


def _komentarze(zrodlo: str) -> Iterator[tuple[int, str]]:
    for znacznik in tokenize.generate_tokens(io.StringIO(zrodlo).readline):
        if znacznik.type == tokenize.COMMENT:
            yield znacznik.start[0], znacznik.string


def _docstringi(drzewo: ast.Module) -> Iterator[tuple[int, str]]:
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not wezel.body:
            continue
        pierwszy = wezel.body[0]
        if (
            isinstance(pierwszy, ast.Expr)
            and isinstance(pierwszy.value, ast.Constant)
            and isinstance(pierwszy.value.value, str)
        ):
            for przesuniecie, wiersz in enumerate(pierwszy.value.value.splitlines()):
                yield pierwszy.lineno + przesuniecie, wiersz


def _tytuly_i_teksty(katalog: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Tytuły aktów i ścieżki ich zapisanych tekstów z `przepisy/akty.toml`, po ELI."""
    with (katalog / "przepisy" / "akty.toml").open("rb") as plik:
        dane = tomllib.load(plik)
    tytuly: dict[str, str] = {}
    pliki: dict[str, str] = {}
    for wpis in dane.get("akt", []):
        eli = str(wpis["eli"])
        if "tytul" in wpis:
            tytuly[eli] = str(wpis["tytul"])
        for tekst in wpis.get("tekst", []):
            if str(tekst["eli_tekstu"]) == eli:
                pliki[eli] = str(tekst["plik"])
    return tytuly, pliki


def _pokaz_ustawe(katalog: Path, eli: str) -> int:
    # Import w funkcji: zmiany_ustawy czyta Miejsce z tego pliku, a na poziomie modułu wyszedłby cykl.
    from zmiany_ustawy import raport

    tytuly, pliki = _tytuly_i_teksty(katalog)
    korzen = os.environ.get(ZMIENNA_KATALOGU, "").strip()
    if eli not in tytuly or eli not in pliki or not korzen:
        print(f"Brak zapisanego tekstu {eli}: sprawdź przepisy/akty.toml i {ZMIENNA_KATALOGU}.")
        return 1
    plik = Path(korzen) / pliki[eli]
    if not plik.is_file():
        print(f"Brak pliku tekstu {plik}.")
        return 1
    wynik = raport(tytuly[eli], plik.read_text(encoding="utf-8"), tytuly, wszystkie_miejsca(katalog))
    print(wynik.tresc)
    return 0


def _sygnatury(sygnatury: Sequence[str]) -> str:
    return ", ".join(sygnatury) if sygnatury else "bez wyroku"


def _sporne() -> tuple[str, ...]:
    wiersze = [
        f"karta {karta.kod}, wyjście {wyjscie.kod}: {_sygnatury([r.sygnatura for r in wyjscie.rozstrzygniecia])}"
        for karta in karty.katalog()
        for wyjscie in karta.wyjscia
        if wyjscie.pewnosc is Pewnosc.SPORNE
    ]
    wiersze.extend(
        f"sposób {sposob.kod}: {_sygnatury([o.sygnatura for o in sposob.orzeczenia])}"
        for sposob in sposoby.katalog()
        if sposob.werdykt is Werdykt.SPORNE
    )
    return tuple(wiersze)


def _pokaz_akt(katalog: Path, eli: str) -> int:
    wlasne = [m for m in wszystkie_miejsca(katalog) if m.eli == eli]
    if not wlasne:
        print(f"Nic w programie nie powołuje jednostek {eli}.")
    for klucz in sorted({_klucz_jednostki(m.jednostka) for m in wlasne}):
        print(klucz)
        for m in wlasne:
            if _klucz_jednostki(m.jednostka) == klucz:
                print(f"  {m.rodzaj.value} {m.nazwa}: {m.jednostka}")
    return 0


def _pokaz_artykul(katalog: Path, eli: str, numer: str) -> int:
    wynik = miejsca(eli, numer, wszystkie_miejsca(katalog))
    if not wynik:
        print(f"Nic w programie nie powołuje {numer} w {eli}.")
    for rodzaj in RodzajMiejsca:
        grupa = [m for m in wynik if m.rodzaj is rodzaj]
        if grupa:
            print(f"{rodzaj.value}:")
            for m in grupa:
                print(f"  {m.nazwa}: {m.jednostka}")
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    katalog: Path = PAKIET,
    pominiete_plik: Path = MAPA_POMINIETE,
) -> int:
    parser = argparse.ArgumentParser(description="Mapa prawa doradcy: miejsca, które powołują jednostki aktów.")
    parser.add_argument("--artykul", nargs=2, metavar=("AKT", "NUMER"), help='np. --artykul DU/1991/350 "art. 22"')
    parser.add_argument("--akt", metavar="AKT", help="np. --akt DU/1991/350")
    parser.add_argument("--sporne", action="store_true", help="wyjścia kart i sposoby SPORNE z sygnaturami")
    parser.add_argument("--sprawdz", action="store_true", help="kontrola powołań i mapa_pominiete.toml")
    parser.add_argument("--ustawa", metavar="AKT", help="raport o ustawie zmieniającej, np. --ustawa DU/2026/1541")
    args = parser.parse_args(argv)
    if args.sprawdz:
        problemy = (
            *bledy_miejsc(wszystkie_miejsca(katalog), wykaz_eli(katalog)),
            *bledy_wzmianek(katalog, wczytaj_pominiete(pominiete_plik)),
        )
        for problem in problemy:
            print(problem)
        return 1 if problemy else 0
    if args.sporne:
        for wiersz in _sporne():
            print(wiersz)
        return 0
    if args.akt is not None:
        return _pokaz_akt(katalog, args.akt)
    if args.artykul is not None:
        eli, numer = args.artykul
        return _pokaz_artykul(katalog, eli, numer)
    if args.ustawa is not None:
        return _pokaz_ustawe(katalog, args.ustawa)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
