"""Uzasadnienie korekty deklaracji przy nadpłacie (art. 81 § 2b Ordynacji).

Jedna reguła dla każdej deklaracji, którą program koryguje: zeznania PIT-36L
(`uslugi.podatki.zeznanie_pit36l_xml`), zeznania PIT-36 (`zeznanie_pit36_xml`) i JPK_V7M
oraz JPK_V7K (`jpk.v7m.generuj`, `jpk.v7k.generuj`). Przepis jest jeden, więc funkcja jest jedna; każdy wołający
podaje tylko własną kwotę nadpłaty.

Próg i jego podstawę trzyma `podatki/rejestr_regul.py`. Moduł nie liczy
deklaracji i nie decyduje o zwrocie. Tekst trafia do pliku korekty (P_ORDZU w JPK,
Zalacznik_ORD-ZU w PIT-36L) i jest zapisany w wierszu `uzasadnienie_korekty` jako ślad w bazie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul

#: Rodzaje deklaracji, przy których program zapisuje uzasadnienie. Zgodne z
#: kolumną `rodzaj` z migracji 0128 i 0305 (PIT-36).
RODZAJE = ("PIT-36L", "PIT-36", "JPK_V7M", "JPK_V7K")


def sprawdz(
    *,
    cel_zlozenia: int,
    nadplata: Decimal | None,
    uzasadnienie: str | None,
    na_dzien: date,
) -> str | None:
    """Odmawia korekty bez wymaganego uzasadnienia i zwraca uzasadnienie bez
    zbędnych spacji (albo None, gdy go nie ma).

    `cel_zlozenia` 1 to złożenie pierwotne: uzasadnienie tam nie ma miejsca i
    jego podanie jest błędem, a nie cichym pominięciem. `cel_zlozenia` 2 to
    korekta: powyżej progu z rejestru (`KOREKTA_PROG_UZASADNIENIA`) bez
    niepustego uzasadnienia odmowa. `nadplata=None` znaczy, że nadpłaty nie da się
    policzyć: wtedy uzasadnienie też jest wymagane. Równy próg przechodzi, bo przepis mówi
    „większej niż”. Na dzień przed wejściem w życie przepisu (1.10.2026) reguły
    nie ma i korekta bez uzasadnienia przechodzi, bo żaden przepis go wtedy nie wymaga."""
    tekst = uzasadnienie.strip() if uzasadnienie else ""
    if cel_zlozenia == 1:
        if tekst:
            raise PodatkiError(
                "Uzasadnienie dotyczy tylko korekty (CelZlozenia 2). Złożenie pierwotne go "
                "nie przyjmuje; usuń uzasadnienie.",
                kod="podatki.uzasadnienie_bez_korekty",
            )
        return None
    if cel_zlozenia != 2:
        raise ValueError(f"CelZlozenia {cel_zlozenia} nie jest obsługiwany przez korektę")
    if not rejestr_regul.obowiazuje_klucz(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, na_dzien):
        return tekst or None
    prog = rejestr_regul.wartosc(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, na_dzien)
    if nadplata is None and not tekst:
        raise PodatkiError(
            "Program nie zna kwoty zobowiązania z pliku złożonego za ten okres, więc nie policzy nadpłaty "
            f"z korekty. Korektę z nadpłatą ponad {prog} zł składa się z pisemnym uzasadnieniem (art. 81 § 2b "
            "Ordynacji podatkowej). Podaj przyczyny korekty (--uzasadnienie).",
            kod="podatki.korekta_bez_uzasadnienia",
        )
    if nadplata is not None and nadplata > prog and not tekst:
        raise PodatkiError(
            f"Korekta z nadpłatą {nadplata} zł jest ponad próg {prog} zł: składa się z "
            "pisemnym uzasadnieniem przyczyn korekty (art. 81 § 2b Ordynacji podatkowej). "
            "Podaj uzasadnienie (--uzasadnienie); bez niego korekta nie powstanie.",
            kod="podatki.korekta_bez_uzasadnienia",
        )
    return tekst or None


def zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    okres: str,
    nadplata: Decimal | None,
    uzasadnienie: str,
) -> None:
    """Zapisuje uzasadnienie przy korekcie, którą program właśnie przygotował.
    Wołający woła w tej samej transakcji co zapis pliku, więc wiersz nie
    zostaje bez pliku ani plik bez wiersza."""
    if rodzaj not in RODZAJE:
        raise ValueError(f"rodzaj korekty {rodzaj!r} nie ma uzasadnienia w programie")
    conn.execute(
        "INSERT INTO uzasadnienie_korekty (rodzaj, okres, nadplata, uzasadnienie) "
        "VALUES (?, ?, ?, ?)",
        (rodzaj, okres, "nieustalona" if nadplata is None else str(nadplata), uzasadnienie),
    )
