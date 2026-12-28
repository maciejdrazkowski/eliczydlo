"""Eksport deterministyczny dziennika zdarzeń (`core.dziennik`) do
`dane/eksport/dziennik-zdarzen.jsonl`.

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

import io
import json
import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import zapisz_atomowo


def eksportuj_dziennik_zdarzen(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT id, ts, operacja, encja, encja_id, command_id, source, reason, entity_id, dane_przed, dane_po "
        "FROM dziennik_zdarzen ORDER BY id"
    ).fetchall()

    bufor = io.StringIO(newline="")
    for w in wpisy:
        rekord = {
            "id": w["id"],
            "ts": w["ts"],
            "operacja": w["operacja"],
            "encja": w["encja"],
            "encja_id": w["encja_id"],
            "command_id": w["command_id"],
            "source": w["source"],
            "reason": w["reason"],
            "entity_id": w["entity_id"],
            "dane_przed": json.loads(w["dane_przed"]) if w["dane_przed"] else None,
            "dane_po": json.loads(w["dane_po"]) if w["dane_po"] else None,
        }
        bufor.write(json.dumps(rekord, ensure_ascii=False, sort_keys=True))
        bufor.write("\n")
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka
