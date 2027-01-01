"""Pokrycie kolumn kwotowych przeniesienia we wszystkich firmach.

Kroki `przeniesienie` w `.github/workflows/grupa.yml` psują kwotę tylko w tych kolumnach, które firma ma,
i zapisują w katalogu pokrycia JSON z kolumnami, które wykryły psucie. Ten skrypt sumuje zapisy wszystkich
firm. Kolumna kwotowa gotowego modułu albo modułu częściowej budowy, której żadna firma nie ma, czerwieni bieg,
bo kontrola negatywna jej nigdy nie sprawdziła.

Użycie z katalogu src: `PYTHONPATH=. python scripts/pokrycie_kwot.py KATALOG --czesciowe rdzen pcc`.
Kod 0: każda wymagana kolumna ma wartość w co najmniej jednej firmie. Kod 1: brak zapisów, braki albo moduł z `--czesciowe` bez opisu.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable, Sequence
from pathlib import Path

from eliczydlo.przeniesienie.budowa import OPISY_DIR
from eliczydlo.przeniesienie.gotowosc import GOTOWE
from eliczydlo.przeniesienie.opis import TypKolumny, wczytaj

KWOTOWE = frozenset((TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL))


def opis_modulu(modul: str) -> Path:
    return OPISY_DIR / f"{modul}.toml"


def wymagane(moduly: Iterable[str]) -> frozenset[str]:
    """Kolumny `tabela.kolumna` typu kwotowego w opisach modułów."""
    wynik: set[str] = set()
    for modul in moduly:
        plik = opis_modulu(modul)
        # Moduł bez starej historii nie ma opisu i nie ma tabel do psucia.
        if not plik.is_file():
            continue
        for tabela in wczytaj(plik).tabele:
            wynik.update(f"{tabela.stara}.{kolumna}" for kolumna, typ in tabela.kolumny.items() if typ in KWOTOWE)
    return frozenset(wynik)


def zebrane(katalog: Path) -> tuple[list[Path], set[str]]:
    """Pliki pokrycia z katalogu i suma kolumn, które miały wartość w którejś firmie."""
    pliki = sorted(katalog.rglob("*.json"))
    pokryte: set[str] = set()
    for plik in pliki:
        dane = json.loads(plik.read_text(encoding="utf-8"))
        pokryte.update(dane["pokryte"])
    return pliki, pokryte


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sprawdza, że każda kolumna kwotowa ma wartość w co najmniej jednej firmie.")
    parser.add_argument("katalog", type=Path)
    parser.add_argument("--czesciowe", nargs="+", required=True, metavar="MODUL")
    args = parser.parse_args(argv)

    gotowe = {gotowy.modul for gotowy in GOTOWE}
    czesciowe = set(args.czesciowe)
    bez_opisu = sorted(modul for modul in gotowe | czesciowe if not opis_modulu(modul).is_file())
    # Moduł częściowej budowy ma historię, więc jego opis musi istnieć. Brak opisu to zwykle literówka,
    # a pominięcie po cichu dałoby zielony bieg przy mniejszej liście kolumn.
    literowki = sorted(modul for modul in czesciowe if modul in bez_opisu)
    if literowki:
        for modul in literowki:
            print(f"::error::moduł {modul} z --czesciowe nie ma opisu w {OPISY_DIR}")
        return 1
    for modul in bez_opisu:
        print(f"pominięto moduł {modul}: nie ma starej historii i tabel do psucia")
    wymagana = wymagane(gotowe | czesciowe)
    pliki, pokryte = zebrane(args.katalog) if args.katalog.is_dir() else ([], set())
    if not pliki:
        print(f"::error::brak zapisów pokrycia w {args.katalog}")
        return 1
    brak = sorted(wymagana - pokryte)
    for kolumna in brak:
        print(f"::error::kolumna kwotowa {kolumna} bez wartości w żadnej firmie, kontrola negatywna jej nie sprawdziła")
    print(f"pokryte {len(wymagana) - len(brak)} z {len(wymagana)} kolumn kwotowych, zapisów firm {len(pliki)}")
    return 1 if brak else 0


if __name__ == "__main__":
    raise SystemExit(main())
