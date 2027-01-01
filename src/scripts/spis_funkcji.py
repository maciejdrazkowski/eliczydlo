"""Spis funkcji do przeniesienia ze starego programu do nowego.

Wiersze powstają z tabel wygenerowanych ze starego kodu: adapterów, tras i usług wejścia.
Skrypt nie przepisuje ich ręcznie. Plik wynikowy zachowuje pola wypełnione przez moduły
(`nowe`, `dowod`, `modul`), więc ponowne uruchomienie nie kasuje cudzej pracy.

Uruchomienie z katalogu `src`:
    python3 scripts/spis_funkcji.py --spis <katalog z tabelami> --wynik tests/dane/funkcje_przeniesienia.tsv
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

LICZBA_ADAPTEROW = 778
LICZBA_TRAS = 599
NAGLOWEK = ("stare", "okno", "strona", "nowe", "dowod", "modul")

# Funkcje okna spoza spisów adapterów, tras i usług. Należą do powłoki programu, a nie do kodu,
# który tabele widzą, więc trzeba je wpisać ręcznie.
POWLOKA: tuple[str, ...] = (
    "nawigacja",
    "menu użytkownika",
    "wybór firmy",
    "wybór roku",
    "pasek środowiska",
    "o programie",
    "ekran awaryjny",
    "nakładka zajętości",
    "stan synchronizacji",
    "pasek kopii",
    "plik z serwera",
    "sprawdzenie stanu polecenia",
    "zapamiętany rozmiar okna",
    "sprawdzenie aktualizacji przy starcie",
    "kopia przed aktualizacją",
    "potwierdzenie kroku nieodwracalnego",
)

# Następcy znani z opisu funkcji. Pozostałe wiersze dostają `nowe` od modułów, więc skrypt niczego nie zgaduje.
ZNANE_NOWE: dict[str, str] = {
    "powloka:wybór roku": "trasa:GET /okres",
    "powloka:o programie": "operacja:rdzen.o_programie",
    # Wysyłki kopii idą bez potwierdzenia: cel i katalogi są w configu, a wysyłka niczego nie kasuje.
    "adapter:wyslij_kopie_do_celow": "operacja:rdzen.kopia_wyslij",
    "adapter:wyslij_pliki_do_celow": "operacja:rdzen.pliki_wyslij",
    # Kwotę przychodu podaje użytkownik i trzyma się ją w pamięci, poza kolejką i dziennikiem.
    "adapter:wyslij_zeznanie_testowo_edeklaracje": "pole:pit.zeznanie_wyslij.przychod",
}


@dataclass(frozen=True, slots=True)
class WierszFunkcji:
    """Jedna funkcja do przeniesienia. `okno` i `strona` to liczby użyć w tych ekranach.

    `modul` wpisuje krok modułu; skrypt go nie zgaduje, tylko zachowuje.
    """

    stare: str
    okno: int
    strona: int
    nowe: str
    dowod: str
    modul: str


def _czytaj(sciezka: Path) -> tuple[dict[str, str], ...]:
    with sciezka.open(encoding="utf-8", newline="") as plik:
        czytnik = csv.reader(plik, delimiter="\t", quoting=csv.QUOTE_NONE)
        naglowek = next(czytnik)
        return tuple(dict(zip(naglowek, wiersz, strict=True)) for wiersz in czytnik if wiersz)


def _nowy(stare: str, okno: int, strona: int) -> WierszFunkcji:
    return WierszFunkcji(stare=stare, okno=okno, strona=strona, nowe=ZNANE_NOWE.get(stare, ""), dowod="", modul="")


def wiersze(adaptery: Path, trasy: Path, uslugi: Path) -> tuple[WierszFunkcji, ...]:
    """Zbiera wiersze z trzech tabel i z listy powłoki, w tej kolejności."""
    wynik: list[WierszFunkcji] = []
    for wiersz in _czytaj(adaptery):
        okno, strona = int(wiersz["okno"]), int(wiersz["strona"])
        if okno > 0 or strona > 0:
            wynik.append(_nowy(f"adapter:{wiersz['adapter']}", okno, strona))
    for wiersz in _czytaj(trasy):
        # Trasy nie mają liczników w tabeli, bo każda z nich obsługuje stronę.
        wynik.append(_nowy(f"trasa:{wiersz['plik']}::{wiersz['funkcja']}", 0, 1))
    for wiersz in _czytaj(uslugi):
        okno, strona = int(wiersz["okno"]), int(wiersz["strona"])
        if okno > 0 or strona > 0:
            wynik.append(_nowy(f"usluga:{wiersz['modul']}.{wiersz['funkcja']}", okno, strona))
    for nazwa in POWLOKA:
        wynik.append(_nowy(f"powloka:{nazwa}", 1, 0))
    return tuple(wynik)


def scal(nowe: tuple[WierszFunkcji, ...], istniejace: tuple[WierszFunkcji, ...]) -> tuple[WierszFunkcji, ...]:
    """Bierze okno i stronę z nowego spisu, a `nowe`, `dowod` i `modul` z istniejącego pliku.

    Wypełniony wiersz, którego źródła już nie ma, to błąd. Jego treść trzeba przenieść
    ręcznie, zanim zniknie z pliku.
    """
    liczniki = Counter(w.stare for w in nowe)
    zdublowane = [klucz for klucz, ile in liczniki.items() if ile > 1]
    if zdublowane:
        raise ValueError(f"zdublowane stare w nowym spisie: {zdublowane}")
    zapamietane = {w.stare: w for w in istniejace}
    if len(zapamietane) != len(istniejace):
        raise ValueError("zdublowane stare w pliku wynikowym")
    for w in istniejace:
        if w.stare not in liczniki and (w.nowe or w.dowod or w.modul):
            raise ValueError(f"wypełniony wiersz nie ma już źródła: {w.stare}")
    wynik: list[WierszFunkcji] = []
    for w in nowe:
        dawny = zapamietane.get(w.stare)
        if dawny is None:
            wynik.append(w)
        else:
            wynik.append(replace(w, nowe=dawny.nowe or w.nowe, dowod=dawny.dowod or w.dowod, modul=dawny.modul))
    return tuple(wynik)


def _wczytaj_wynik(sciezka: Path) -> tuple[WierszFunkcji, ...]:
    if not sciezka.exists():
        return ()
    return tuple(
        WierszFunkcji(
            stare=w["stare"],
            okno=int(w["okno"]),
            strona=int(w["strona"]),
            nowe=w["nowe"],
            dowod=w["dowod"],
            modul=w["modul"],
        )
        for w in _czytaj(sciezka)
    )


def _zapisz(sciezka: Path, spis: tuple[WierszFunkcji, ...]) -> None:
    with sciezka.open("w", encoding="utf-8", newline="") as plik:
        pisarz = csv.writer(plik, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE)
        pisarz.writerow(NAGLOWEK)
        for w in spis:
            pisarz.writerow((w.stare, w.okno, w.strona, w.nowe, w.dowod, w.modul))


def _policz(spis: tuple[WierszFunkcji, ...], prefiks: str) -> int:
    return sum(1 for w in spis if w.stare.startswith(prefiks))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Buduje spis funkcji do przeniesienia z tabel starego kodu.")
    parser.add_argument("--spis", type=Path, required=True, help="katalog z adaptery.tsv, trasy.tsv i uslugi-wejscia.tsv")
    parser.add_argument("--wynik", type=Path, required=True, help="plik TSV do zapisania")
    args = parser.parse_args(argv)
    adaptery = args.spis / "adaptery.tsv"
    trasy = args.spis / "trasy.tsv"
    uslugi = args.spis / "uslugi-wejscia.tsv"

    liczba_adapterow = len(_czytaj(adaptery))
    liczba_tras = len(_czytaj(trasy))
    if liczba_adapterow != LICZBA_ADAPTEROW or liczba_tras != LICZBA_TRAS:
        print(
            f"błąd wejścia: {liczba_adapterow} adapterów i {liczba_tras} tras, "
            f"oczekiwano {LICZBA_ADAPTEROW} i {LICZBA_TRAS}",
            file=sys.stderr,
        )
        return 1

    try:
        spis = scal(wiersze(adaptery, trasy, uslugi), _wczytaj_wynik(args.wynik))
    except ValueError as blad:
        print(f"błąd: {blad}", file=sys.stderr)
        return 1
    _zapisz(args.wynik, spis)

    przyjete = _policz(spis, "adapter:")
    print(f"adaptery: {przyjete} przyjętych, {LICZBA_ADAPTEROW - przyjete} pominiętych z {LICZBA_ADAPTEROW}")
    print(f"trasy: {_policz(spis, 'trasa:')}")
    print(f"usługi: {_policz(spis, 'usluga:')}")
    print(f"powłoka: {_policz(spis, 'powloka:')}")
    print(f"razem: {len(spis)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
