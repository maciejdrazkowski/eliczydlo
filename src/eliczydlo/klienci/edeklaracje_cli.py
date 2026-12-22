"""Polecenia `edeklaracje wyslij` i `edeklaracje status`.

Parser i dyspozytor stoją w `__main__.py` przy kotwicy ścieżki C (test
reguły 9 czyta tylko AST `__main__.py`); tutaj są same handlery. Otwarcie
bazy i koperta kontekstu przychodzą z `__main__` (`_polecenie_edeklaracje`),
żeby ten moduł nie importował `__main__`.

Dane autoryzujące idą z konfiguracji, łącznie z kwotą przychodu
(`[jpk] kwota_przychodu_{rok kwoty}`, rok kwoty to rok składania minus 2, tak
jak okno i strona). `--kwota-przychodu` jest awaryjny: nie trafia do dziennika
(powód koperty go nie zawiera), ale zostaje w historii powłoki."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from eliczydlo.bledy import (
    DeklaracjeError,
    KonfiguracjaError,
    NieprawidloweDaneError,
    OdpytywanieUPOError,
)
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.edeklaracje.bramka import rok_kwoty_autoryzujacej
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from eliczydlo.uslugi.edeklaracje import WynikWyslania

_BLEDY = (
    DeklaracjeError,
    NieprawidloweDaneError,
    KonfiguracjaError,
)


def _polecenie_status(plik: str, ref_id: str, srodowisko: str) -> str:
    return f"`edeklaracje status --plik {plik} --numer {ref_id} --srodowisko {srodowisko}`"


def _drukuj(wynik: WynikWyslania, plik: str) -> int:
    print(f"Środowisko: {wynik.srodowisko}")
    print(f"Numer referencyjny: {wynik.ref_id}")
    print(f"Status bramki: {wynik.status} ({wynik.status_opis})")
    ponow = _polecenie_status(plik, wynik.ref_id, wynik.srodowisko)
    if wynik.przyjete:
        if wynik.blad_zapisu_upo is not None:
            print(
                f"Bramka wydała UPO, ale pliku nie zapisano ({wynik.blad_zapisu_upo}). "
                f"Pobierz je ponownie: {ponow}.",
                file=sys.stderr,
            )
        else:
            print(f"UPO zapisane: {wynik.sciezka_upo}")
        if wynik.srodowisko != "prod":
            print(
                "  To UPO testowe: zeznanie NIE zostało złożone w urzędzie "
                "i nie ma wpisu w rejestrze złożeń."
            )
        return 0 if wynik.blad_zapisu_upo is None else 1
    if wynik.odrzucone:
        print("Bramka odrzuciła dokument.", file=sys.stderr)
        return 1
    if wynik.blad_zadania:
        print(
            "Bramka zgłosiła błąd komunikatu albo serwera (status 1xx); to nie "
            f"jest odrzucenie dokumentu. Sprawdź stan ponownie: {ponow}.",
            file=sys.stderr,
        )
        return 1
    if wynik.upo_niedostepne:
        print(f"Przetwarzanie zakończone, ale UPO jeszcze niedostępne. Sprawdź później: {ponow}.")
        return 2
    if not wynik.w_trakcie:
        print(
            f"Status {wynik.status} nie jest obsługiwany przez program. "
            f"Sprawdź stan ponownie: {ponow}.",
            file=sys.stderr,
        )
        return 1
    print(f"Dokument jest jeszcze przetwarzany. Sprawdź stan później: {ponow}.")
    return 2


def wyslij(
    args: argparse.Namespace, cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
) -> int:
    teraz = datetime.now()
    print(
        f"Kwota autoryzująca dotyczy roku {rok_kwoty_autoryzujacej(teraz.year)} "
        "(rok składania minus 2)."
    )
    try:
        wynik = uslugi_edeklaracje.wyslij_zeznanie(
            cfg,
            conn,
            Path(args.plik),
            kontekst=kontekst,
            kwota_przychodu=args.kwota_przychodu,
            srodowisko=args.srodowisko,
            okres=str(args.rok) if args.rok is not None else None,
            teraz=teraz,
        )
    except OdpytywanieUPOError as blad:
        print(str(blad), file=sys.stderr)
        print(f"Numer referencyjny: {blad.ref_id}")
        print(f"Sprawdź stan: {_polecenie_status(args.plik, blad.ref_id, blad.srodowisko)}.")
        return 2
    except _BLEDY as blad:
        print(str(blad), file=sys.stderr)
        return 1
    return _drukuj(wynik, args.plik)


def status(
    args: argparse.Namespace, cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
) -> int:
    try:
        wynik = uslugi_edeklaracje.sprawdz_status_zeznania(
            conn,
            args.numer,
            Path(args.plik),
            kontekst=kontekst,
            srodowisko=args.srodowisko,
            okres=str(args.rok) if args.rok is not None else None,
        )
    except _BLEDY as blad:
        print(str(blad), file=sys.stderr)
        return 1
    return _drukuj(wynik, args.plik)
