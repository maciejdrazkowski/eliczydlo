"""Eksport deterministyczny dziennika zdarzeń (`core.dziennik`) do
`dane/eksport/dziennik-zdarzen.jsonl` —.

`core` eksportuje wyłącznie tabelę, którą sam tworzy i sam zapisuje
(`dziennik_zdarzen`); eksporty tabel domenowych (KPIR, remanent, środki
trwałe) żyją w modułach, które je piszą (`eliczydlo.kpir.eksport`) —
`core` nie wolno zależeć od niczego domenowego.

Determinizm (wymóg do zadania "eksport ma być deterministyczny — to samo
wejście daje bajt w bajt ten sam plik"): pełny, deterministyczny zrzut
CAŁEJ tabeli przy każdym wywołaniu — posortowany po `id`, jedna linia
JSON na wpis, klucze JSON posortowane, bez timestampu GENERACJI w treści
(`ts` w rekordzie to czas zdarzenia zapisany w bazie przy insercie, nie
czas eksportu). To świadome uproszczenie względem literalnego brzmienia
planu ("append-only, dopisywany przy każdym eksporcie"): pełny
deterministyczny zrzut jest silniejszą gwarancją (ten sam stan bazy =
bajt w bajt ten sam plik, niezależnie od historii wcześniejszych
eksportów) przy zachowaniu tej samej właściwości audytowej — diff w
gicie i tak pokazuje wyłącznie nowe/zmienione linie na końcu pliku,
skoro `dziennik_zdarzen` jest append-only (core.dziennik nie eksportuje
update/delete)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def eksportuj_dziennik_zdarzen(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT id, ts, operacja, encja, dane_przed, dane_po FROM dziennik_zdarzen ORDER BY id"
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="\n") as f:
        for w in wpisy:
            rekord = {
                "id": w["id"],
                "ts": w["ts"],
                "operacja": w["operacja"],
                "encja": w["encja"],
                "dane_przed": json.loads(w["dane_przed"]) if w["dane_przed"] else None,
                "dane_po": json.loads(w["dane_po"]) if w["dane_po"] else None,
            }
            f.write(json.dumps(rekord, ensure_ascii=False, sort_keys=True))
            f.write("\n")
    return sciezka
