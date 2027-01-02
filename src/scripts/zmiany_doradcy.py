"""Kontrola „Zmian w prawie”: walidator listy i cytaty z tekstów aktów, z numerem wiersza przy każdym błędzie.

Polecenie: `python scripts/zmiany_doradcy.py --teksty /root/akty-eli`. Kończy się kodem 1, gdy walidator albo
którykolwiek cytat ma błąd. Każdy cytat szuka się w tekście aktu na dzień zmiany, jak w `sposoby_doradcy.py`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cytaty import sprawdz_cytat
from eliczydlo.moduly.doradca.zmiany import bledy_zmian, wczytaj_zmiany
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.odmowa import Odmowa


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sprawdza zmiany w prawie: walidator i cytaty z tekstów aktów.")
    parser.add_argument("--teksty", required=True, type=Path, help="katalog tekstów aktów, jak w akty.toml")
    args = parser.parse_args(argv)
    przepisy = zbior.wczytaj()
    zmiany = wczytaj_zmiany()
    bledy = list(bledy_zmian(zmiany, przepisy.stan_prawny))
    for numer, z in enumerate(zmiany.zmiany, start=1):
        for podstawa in z.podstawy:
            try:
                wynik = sprawdz_cytat(przepisy, args.teksty, podstawa, z.od)
            except (ValueError, KeyError, Odmowa) as blad:
                bledy.append(f"wiersz {numer} ({z.kod}): {blad}")
                continue
            if not wynik.znaleziony:
                bledy.append(f"wiersz {numer} ({z.kod}): cytatu nie ma w tekście {podstawa.eli}, {podstawa.jednostka}")
    for blad in bledy:
        print(f"BŁĄD {blad}")
    print(f"Zmiany: {len(zmiany.zmiany)}, błędy {len(bledy)}.")
    return 1 if bledy else 0


if __name__ == "__main__":
    sys.exit(main())
