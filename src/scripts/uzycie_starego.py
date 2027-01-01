"""Użycie starego modułu w drzewie: kto go importuje i kto wymienia jego tabele w SQL.

SQL sklejany w kodzie (łączenie, f-string, `format`) nie daje się rozstrzygnąć statycznie,
więc każde takie zapytanie trafia na listę „sprawdź ręcznie” i nie liczy się do braków.
Tryb `usuniecie` sprawdza K1, K4 i K5. Importy nowych modułów (`moduly`) nie liczą się do K4 i K5.
K2, K3 i K6 zależą od wydań i czasu, więc wypisuje je do potwierdzenia.

Uruchomienie z katalogu `src/`:
    python scripts/uzycie_starego.py --modul pcc --drzewo .
    python scripts/uzycie_starego.py --modul pcc --drzewo . --tryb usuniecie
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
# Pakiet `eliczydlo` leży w `src/`, więc skrypt szuka go tam tak samo jak `zakres_kroku.py`.
sys.path.insert(0, str(SRC))

from eliczydlo.przeniesienie import gotowosc  # noqa: E402
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy  # noqa: E402

LOS_TABEL = Path("eliczydlo") / "silnik" / "baza" / "los_tabel.tsv"
LOS_TESTOW = Path("tests") / "LOS.tsv"
# Kod nowy nie liczy się do K4: jego zgodność pilnują testy architektury, nie ten skrypt.
# Testy nie są modułami, więc ich importy sprawdza K5.
POMIJANE_W_K4 = (
    Path("eliczydlo") / "moduly",
    Path("eliczydlo") / "silnik",
    Path("eliczydlo") / "przeniesienie",
    Path("tests"),
)
SLOWA_SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|FROM|JOIN|INTO)\b", re.IGNORECASE)
LOS_DO_DECYZJI = "DO_DECYZJI"
DO_POTWIERDZENIA = (
    "K2: wyszło co najmniej jedno wydanie, w którym formy mogły się przełączyć i cofnąć",
    "K3: firmy właściciela o tych formach pracują w nowych księgach i minął czas cofnięcia",
    "K6: opis wydania podaje numer ostatniego wydania ze starym modułem",
)


class RodzajUzycia(Enum):
    IMPORT = "import"
    SQL = "sql"
    SQL_SKLEJANY = "sql_sklejany"


@dataclass(frozen=True, slots=True)
class Uzycie:
    plik: Path
    linia: int
    rodzaj: RodzajUzycia
    opis: str


@dataclass(frozen=True, slots=True)
class Wynik:
    braki: tuple[str, ...]
    reczne: tuple[Uzycie, ...]


def uzycia(modul: str, drzewo: Path) -> tuple[Uzycie, ...]:
    """Importy modułu i zapytania SQL z tabelami modułu w całym drzewie, posortowane po pliku i linii."""
    return _przeglad(modul, drzewo, pomin_nowe=False)


def usuniecie(modul: str, drzewo: Path) -> Wynik:
    """Braki K1, K4 i K5 oraz sklejany SQL do ręcznego sprawdzenia. Pusty `braki` znaczy, że warunki są spełnione."""
    przeglad = [u for u in _przeglad(modul, drzewo, pomin_nowe=True) if not _w_pomijanych(u.plik)]
    reczne = tuple(u for u in przeglad if u.rodzaj is RodzajUzycia.SQL_SKLEJANY)
    braki = (*_k1(modul), *_k4(przeglad), *_k5(modul, drzewo))
    return Wynik(braki, reczne)


def _przeglad(modul: str, drzewo: Path, *, pomin_nowe: bool) -> tuple[Uzycie, ...]:
    tabele = _tabele_modulu(modul, drzewo)
    wynik: list[Uzycie] = []
    for plik in _pliki_python(drzewo):
        wzgledny = plik.relative_to(drzewo)
        drzewo_skladni = _drzewo_skladni(plik)
        wynik.extend(_importy(drzewo_skladni, modul, wzgledny, pomin_nowe=pomin_nowe))
        wynik.extend(_sql(drzewo_skladni, tabele, wzgledny))
    return tuple(sorted(wynik, key=lambda u: (u.plik, u.linia, u.rodzaj.value)))


def _w_pomijanych(plik: Path) -> bool:
    return any(plik.is_relative_to(pomijany) for pomijany in POMIJANE_W_K4)


def _pliki_python(drzewo: Path) -> Iterator[Path]:
    for plik in sorted(drzewo.rglob("*.py")):
        if "__pycache__" not in plik.parts:
            yield plik


def _drzewo_skladni(plik: Path) -> ast.Module:
    try:
        return ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
    except (SyntaxError, UnicodeDecodeError) as blad:
        raise ValueError(f"{plik}: nie da się przeczytać: {blad}") from blad


def _importy(drzewo_skladni: ast.Module, modul: str, plik: Path, *, pomin_nowe: bool) -> Iterator[Uzycie]:
    for wezel in ast.walk(drzewo_skladni):
        if isinstance(wezel, ast.Import):
            kandydaci = [alias.name for alias in wezel.names]
        elif isinstance(wezel, ast.ImportFrom):
            baza = wezel.module or ""
            kandydaci = [baza, *(f"{baza}.{alias.name}" if baza else alias.name for alias in wezel.names)]
        else:
            continue
        # Składnik ścieżki, a nie podciąg: `pcc` trafia w `podatki.pcc`, ale nie w `pcc_stary`.
        trafione = [k for k in kandydaci if k and modul in k.split(".") and not (pomin_nowe and _nowy_modul(k))]
        if trafione:
            yield Uzycie(plik, wezel.lineno, RodzajUzycia.IMPORT, f"import {trafione[0]}")


def _nowy_modul(import_: str) -> bool:
    # Nowe moduły leżą w pakiecie `moduly`. Strona i porównanie importują je z prefiksem `eliczydlo` albo bez niego,
    # a testy wejść biorą przykłady nowych modułów z `tests.moduly`.
    skladniki = import_.split(".")
    if skladniki[:1] in (["eliczydlo"], ["tests"]):
        skladniki = skladniki[1:]
    return skladniki[:1] == ["moduly"]


def _sql(drzewo_skladni: ast.Module, tabele: tuple[str, ...], plik: Path) -> Iterator[Uzycie]:
    if not tabele:
        return
    rodzice = {dziecko: rodzic for rodzic in ast.walk(drzewo_skladni) for dziecko in ast.iter_child_nodes(rodzic)}
    wzorzec = re.compile(r"\b(" + "|".join(re.escape(t) for t in sorted(tabele, key=len, reverse=True)) + r")\b")
    widziane: set[ast.AST] = set()
    for wezel in ast.walk(drzewo_skladni):
        if not (isinstance(wezel, ast.Constant) and isinstance(wezel.value, str)):
            continue
        gora = _gora_zlozenia(wezel, rodzice)
        if gora in widziane:
            continue
        widziane.add(gora)
        tekst = "".join(c.value for c in ast.walk(gora) if isinstance(c, ast.Constant) and isinstance(c.value, str))
        if not SLOWA_SQL.search(tekst):
            continue
        if not isinstance(gora, ast.Constant):
            # Tabela może być złożona w biegu, więc sklejany SQL idzie na listę ręczną bez względu na nazwy.
            yield Uzycie(plik, gora.lineno, RodzajUzycia.SQL_SKLEJANY, "sprawdź ręcznie")
            continue
        nazwy = sorted(set(wzorzec.findall(tekst)))
        if nazwy:
            yield Uzycie(plik, gora.lineno, RodzajUzycia.SQL, ", ".join(nazwy))


def _gora_zlozenia(wezel: ast.expr, rodzice: dict[ast.AST, ast.AST]) -> ast.expr:
    # Wspina się po `+`, `%`, f-stringu i `.format(...)`, żeby jedno zapytanie dało jedną pozycję.
    gora = wezel
    while True:
        rodzic = rodzice.get(gora)
        if isinstance(rodzic, ast.BinOp) and isinstance(rodzic.op, (ast.Add, ast.Mod)):
            gora = rodzic
        elif isinstance(rodzic, ast.JoinedStr):
            gora = rodzic
        elif isinstance(rodzic, ast.Attribute) and rodzic.attr == "format":
            wolanie = rodzice.get(rodzic)
            if not isinstance(wolanie, ast.Call):
                return gora
            gora = wolanie
        else:
            return gora


def _tabele_modulu(modul: str, drzewo: Path) -> tuple[str, ...]:
    # Pierwszy wiersz to nagłówek: stara|los|nowa|modul|powod. Kolumna `modul` wskazuje moduł ładujący tabelę.
    # Zły wiersz zatrzymuje kontrolę: po cichu pominięta tabela zostawiłaby zapytania do niej bez sprawdzenia.
    wiersze = (drzewo / LOS_TABEL).read_text(encoding="utf-8").splitlines()[1:]
    tabele: list[str] = []
    for nr, wiersz in enumerate(wiersze, start=2):
        kolumny = wiersz.split("|")
        if len(kolumny) != 5:
            raise ValueError(f"{LOS_TABEL.as_posix()}, wiersz {nr}: {len(kolumny)} pól zamiast 5")
        if kolumny[3] == modul:
            tabele.append(kolumny[0])
    return tuple(tabele)


def _k1(modul: str) -> tuple[str, ...]:
    """Każda dopuszczalna forma i każdy dopuszczalny wspólnik, którzy używają modułu, mają gotowe moduły.

    Cechy liczy `gotowosc._moduly_cech`, tak jak `gotowosc.brakujace`. Moduł spoza `WYMAGANIA` dokładają dane firmy,
    więc musi być gotowy w każdej dopuszczalnej formie i u każdego dopuszczalnego wspólnika.
    """
    poza_wymaganiami = not any(modul in moduly for _, moduly in gotowosc.WYMAGANIA)
    braki: list[str] = []
    for kto, zbior in (("forma", DOPUSZCZALNE), ("wspólnik", DOPUSZCZALNE_WSPOLNIKA)):
        for cechy in zbior:
            wymagane = gotowosc._moduly_cech(cechy)
            if modul in wymagane:
                potrzebne: frozenset[str] = wymagane
            elif poza_wymaganiami:
                potrzebne = frozenset({modul})
            else:
                continue
            for wymagany in sorted(potrzebne):
                if not gotowosc._gotowy(wymagany, cechy):
                    braki.append(f"K1: {kto} {_opis(cechy)} bez gotowego modułu {wymagany}")
    return tuple(braki)


def _opis(cechy: Cechy) -> str:
    return f"{cechy.forma.name}, {cechy.ksiega.name}, {cechy.opodatkowanie.name}, {cechy.vat.name}"


def _k4(przeglad: Sequence[Uzycie]) -> tuple[str, ...]:
    """Żaden stary kod nie importuje modułu ani nie czyta jego tabel. Sklejany SQL idzie na listę ręczną."""
    return tuple(
        f"K4: {u.plik}:{u.linia} {u.opis}" for u in przeglad if u.rodzaj is not RodzajUzycia.SQL_SKLEJANY
    )


def _k5(modul: str, drzewo: Path) -> tuple[str, ...]:
    """Każdy test, który importuje moduł, ma los w `tests/LOS.tsv` i nie jest `DO_DECYZJI`."""
    losy = _losy_testow(drzewo)
    braki: list[str] = []
    for plik in _pliki_python(drzewo / "tests"):
        wzgledny = plik.relative_to(drzewo)
        importy = _importy(_drzewo_skladni(plik), modul, wzgledny, pomin_nowe=True)
        if not any(u.rodzaj is RodzajUzycia.IMPORT for u in importy):
            continue
        los = _los_pliku(wzgledny, losy)
        if los is None:
            braki.append(f"K5: test {wzgledny} bez wiersza w LOS.tsv")
        elif LOS_DO_DECYZJI in los:
            braki.append(f"K5: test {wzgledny} ma los {LOS_DO_DECYZJI}")
        elif "" in los:
            braki.append(f"K5: test {wzgledny} ma wiersz bez losu")
    return tuple(braki)


def _losy_testow(drzewo: Path) -> dict[str, tuple[str, ...]]:
    """Losy wszystkich wierszy każdego pliku. Plik ma wiele wierszy, gdy jego testy rozliczają się osobno."""
    naglowek, *wiersze = (drzewo / LOS_TESTOW).read_text(encoding="utf-8").splitlines()
    liczba_kolumn = len(naglowek.split("\t"))
    losy: dict[str, list[str]] = {}
    # Kolumny: plik, testy, testow, los, ... Wiersz bez losu zostaje pusty, co też jest brakiem.
    for nr, wiersz in enumerate(wiersze, start=2):
        kolumny = wiersz.split("\t")
        if len(kolumny) != liczba_kolumn:
            raise ValueError(f"{LOS_TESTOW.as_posix()}, wiersz {nr}: {len(kolumny)} pól zamiast {liczba_kolumn}")
        losy.setdefault(kolumny[0], []).append(kolumny[3])
    return {plik: tuple(lista) for plik, lista in losy.items()}


def _los_pliku(wzgledny: Path, losy: dict[str, tuple[str, ...]]) -> tuple[str, ...] | None:
    """Losy wszystkich wierszy pliku albo None, gdy pliku nie ma w LOS.tsv."""
    # LOS.tsv zapisuje ścieżkę od korzenia repozytorium, więc dopasowuje się końcówką.
    pasujace = [
        los for plik, los in losy.items() if plik == wzgledny.as_posix() or plik.endswith("/" + wzgledny.as_posix())
    ]
    if not pasujace:
        return None
    return tuple(los for grupa in pasujace for los in grupa)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="uzycie_starego")
    parser.add_argument("--modul", required=True)
    parser.add_argument("--drzewo", type=Path, required=True)
    parser.add_argument("--tryb", choices=("uzycie", "usuniecie"), default="uzycie")
    args = parser.parse_args(argv)
    drzewo: Path = args.drzewo.resolve()
    try:
        if args.tryb == "uzycie":
            return _wypisz_uzycia(args.modul, drzewo)
        return _wypisz_usuniecie(args.modul, drzewo)
    except (OSError, ValueError) as blad:
        print(f"BLAD PRZYGOTOWANIA: {blad}", file=sys.stderr)
        return 2


def _wypisz_uzycia(modul: str, drzewo: Path) -> int:
    wszystkie = uzycia(modul, drzewo)
    for u in wszystkie:
        if u.rodzaj is not RodzajUzycia.SQL_SKLEJANY:
            print(f"{u.plik}:{u.linia} {u.rodzaj.value} {u.opis}")
    _wypisz_reczne([u for u in wszystkie if u.rodzaj is RodzajUzycia.SQL_SKLEJANY])
    return 0


def _wypisz_usuniecie(modul: str, drzewo: Path) -> int:
    wynik = usuniecie(modul, drzewo)
    for brak in wynik.braki:
        print(brak)
    _wypisz_reczne(wynik.reczne)
    for linia in DO_POTWIERDZENIA:
        print(f"do potwierdzenia: {linia}")
    if wynik.braki:
        print(f"usunięcie modułu {modul} zablokowane")
        return 1
    return 0


def _wypisz_reczne(reczne: Sequence[Uzycie]) -> None:
    print(f"sprawdź ręcznie ({len(reczne)})")
    for u in reczne:
        print(f"{u.plik}:{u.linia}")


if __name__ == "__main__":
    raise SystemExit(main())
