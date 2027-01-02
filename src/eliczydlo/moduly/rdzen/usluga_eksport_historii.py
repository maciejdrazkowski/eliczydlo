"""Eksport dziennika zdarzeń firmy do pliku JSON Lines: jeden wpis w wierszu, rosnąco po numerze.

Plik nie ma czasu utworzenia, więc ten sam stan bazy daje te same bajty.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik

NAZWA_PLIKU_EKSPORTU = "dziennik.jsonl"
TYP_PLIKU_EKSPORTU = "application/x-ndjson"
# Kolumny, w których SQLite trzyma JSON jako tekst. Eksport wstawia je jako obiekty, nie jako napisy z cudzysłowami.
KOLUMNY_JSON = ("przed_json", "po_json")


@dataclass(frozen=True, slots=True)
class EksportHistorii:
    """Eksport nie ma pól: bierze cały dziennik otwartej firmy."""


def eksport_historii(k: Kontekst, p: EksportHistorii) -> Plik:
    # Nazwy kolumn idą z tabeli, a nie z osobnej listy, więc dziennik zawsze eksportuje wszystko, co ma.
    kursor = k.conn.execute("SELECT * FROM dziennik_zdarzen ORDER BY id")
    kolumny = tuple(str(opis[0]) for opis in kursor.description or ())
    wiersze: list[tuple[object, ...]] = kursor.fetchall()
    linie = [json.dumps(_wpis(kolumny, wiersz), ensure_ascii=False, sort_keys=True) for wiersz in wiersze]
    tresc = "".join(f"{linia}\n" for linia in linie).encode("utf-8")
    return Plik(nazwa=NAZWA_PLIKU_EKSPORTU, typ_mime=TYP_PLIKU_EKSPORTU, tresc=tresc)


def _wpis(kolumny: tuple[str, ...], wiersz: tuple[object, ...]) -> dict[str, object]:
    wpis: dict[str, object] = {}
    for kolumna, wartosc in zip(kolumny, wiersz, strict=True):
        wpis[kolumna] = _json_pola(kolumna, wartosc)
    return wpis


def _json_pola(kolumna: str, wartosc: object) -> object:
    """Zapis JSON w kolumnie jako obiekt. Tekst, którego nie da się odczytać, zostaje bez zmian."""
    if kolumna not in KOLUMNY_JSON or not isinstance(wartosc, str):
        return wartosc
    try:
        zparsowane: object = json.loads(wartosc)
    except json.JSONDecodeError:
        return wartosc
    return zparsowane
