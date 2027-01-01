"""Wejście porównania: `stary`, `nowy`, `porownaj`, `przypadki` i `zamkniecie`.

Kod 0: zgodnie albo rozstrzygnięte. Kod 1: różnica bez rozstrzygnięcia albo niespełniony warunek.
Kod 2: błąd przygotowania. Stary program ma drzewo bez nowego silnika, więc ten moduł importuje
tylko to, co jest w obu drzewach. Każde polecenie importuje nowy kod dopiero wtedy, gdy go potrzebuje.
"""

import argparse
import io
import sys
from collections.abc import Sequence
from pathlib import Path

import eliczydlo
from porownanie.stare import stary
from porownanie.strony import BladPrzygotowania
from porownanie.zapis import zapisz


class _Argumenty(argparse.Namespace):
    polecenie: str
    modul: str
    katalog: Path
    drzewo: Path
    firma: str


def _drzewo_wlasciwe(drzewo: Path) -> bool:
    """Porównanie ma liczyć na drzewie wskazanym przez `--drzewo`, a nie na kodzie z bieżącego katalogu."""
    return Path(eliczydlo.__file__).resolve().is_relative_to(drzewo.resolve())


def _przypadki(modul: str, katalog: Path) -> int:
    from porownanie.przyklady import jako_przypadek
    from porownanie.zamkniecie import PLIK_PRZYPADKOW
    from przyklady.format import BladPrzykladu, wczytaj_modul

    try:
        # Do porównania wchodzą tylko przykłady z potwierdzeniem drugiej sesji.
        przypadki = tuple(jako_przypadek(p) for p in wczytaj_modul(modul) if p.sprawdzenie is not None)
    except BladPrzykladu as blad:
        print(f"BLAD PRZYGOTOWANIA: {blad}", file=sys.stderr)
        return 2
    if not przypadki:
        print(f"BLAD PRZYGOTOWANIA: moduł {modul} nie ma przykładów ze [sprawdzenie]", file=sys.stderr)
        return 2

    katalog.mkdir(parents=True, exist_ok=True)
    zapisz(katalog / PLIK_PRZYPADKOW, przypadki)
    return 0


def _nowy(firma: str, katalog: Path) -> int:
    from porownanie.strona_nowa import nowy

    nowy(firma, katalog)
    return 0


def _porownaj(modul: str, katalog: Path) -> int:
    from porownanie.wyniki import czekajace, porownaj_modul

    for czeka in czekajace(modul, katalog):
        print(czeka)
    braki = porownaj_modul(modul, katalog)
    for brak in braki:
        print(brak)
    if braki:
        print(f"moduł {modul} ma różnice bez rozstrzygnięcia")
        return 1
    print(f"moduł {modul} zgodny albo rozstrzygnięty")
    return 0


def _zamkniecie(modul: str, katalog: Path) -> int:
    """Kod 0, gdy Z1 do Z7 są spełnione. Każdy złamany warunek wypisuje się z nazwą, kod 1."""
    from porownanie.zamkniecie import Z8_OPIS, sprawdz_modul

    braki = sprawdz_modul(modul, katalog)
    for brak in braki:
        print(brak)
    print(Z8_OPIS)
    if braki:
        print(f"moduł {modul} nie jest gotowy")
        return 1
    print(f"moduł {modul} gotowy: Z1 do Z7 spełnione")
    return 0


def _zasiew(firma: str, katalog: Path) -> int:
    # Import leniwy: zasiew ciągnie stare usługi, których drzewo nowe nie ma.
    from porownanie.zasiew import zasiej

    wynik = zasiej(firma, katalog)
    for niezasiane in wynik.niezasiane:
        print(f"NIE ZASIANO: {niezasiane}")
    return 0


def _uruchom(args: _Argumenty) -> int:
    if args.polecenie == "zamkniecie":
        return _zamkniecie(args.modul, args.katalog)
    if args.polecenie == "porownaj":
        return _porownaj(args.modul, args.katalog)
    if not _drzewo_wlasciwe(args.drzewo):
        print(f"BLAD PRZYGOTOWANIA: eliczydlo ładuje się spoza {args.drzewo}", file=sys.stderr)
        return 2
    if args.polecenie == "zasiew":
        return _zasiew(args.firma, args.katalog)
    if args.polecenie == "stary":
        stary(args.firma, args.katalog)
        return 0
    if args.polecenie == "nowy":
        return _nowy(args.firma, args.katalog)
    return _przypadki(args.modul, args.katalog)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="porownanie")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)

    przypadki_parser = polecenia.add_parser("przypadki", help="zapisz przykłady modułu jako przypadki")
    przypadki_parser.add_argument("--modul", required=True)
    przypadki_parser.add_argument("--katalog", type=Path, required=True)
    przypadki_parser.add_argument("--drzewo", type=Path, required=True)

    for nazwa, opis in (
        ("stary", "zapisz zdarzenia firmy starym programem i odpowiedzi"),
        ("nowy", "zbuduj nową bazę z kopii i zapisz odpowiedzi nowego silnika"),
    ):
        strona = polecenia.add_parser(nazwa, help=opis)
        strona.add_argument("--firma", required=True)
        strona.add_argument("--katalog", type=Path, required=True)
        strona.add_argument("--drzewo", type=Path, required=True)

    porownaj_parser = polecenia.add_parser("porownaj", help="porównaj odpowiedzi stron dla modułu")
    porownaj_parser.add_argument("--modul", required=True)
    porownaj_parser.add_argument("--katalog", type=Path, required=True)

    zasiew_parser = polecenia.add_parser("zasiew", help="załóż config.toml i stara.sqlite starym programem z firmy")
    zasiew_parser.add_argument("--firma", required=True)
    zasiew_parser.add_argument("--katalog", type=Path, required=True)
    zasiew_parser.add_argument("--drzewo", type=Path, required=True)

    zamkniecie_parser = polecenia.add_parser("zamkniecie", help="sprawdź warunki Z1 do Z7 gotowości modułu")
    zamkniecie_parser.add_argument("--modul", required=True)
    zamkniecie_parser.add_argument("--katalog", type=Path, required=True)

    args = parser.parse_args(argv, namespace=_Argumenty())
    try:
        return _uruchom(args)
    except (BladPrzygotowania, OSError, ValueError) as blad:
        # Nieczytelny plik, zły modul albo zły stan katalogu to błąd przygotowania, nie różnica.
        print(f"BLAD PRZYGOTOWANIA: {blad}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # Wynik idzie do kroku CI, a na Windows potok ma kodowanie cp1252, które nie zna polskich liter.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
