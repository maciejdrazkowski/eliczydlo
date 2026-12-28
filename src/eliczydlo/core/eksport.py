"""Eksport deterministyczny dziennika zdarzeń (`core.dziennik`) do
`dane/eksport/dziennik-zdarzen.jsonl`.

`core` eksportuje wyłącznie tabelę, którą sam tworzy i sam zapisuje
(`dziennik_zdarzen`); eksporty tabel domenowych (KPIR, remanent, środki
trwałe) żyją w modułach, które je piszą (`eliczydlo.kpir.eksport`) —
`core` nie wolno zależeć od niczego domenowego.

Determinizm: ten sam stan bazy daje bajt w bajt ten sam plik. Każdy wiersz
to jedna linia JSON z posortowanymi kluczami, bez znacznika czasu
generacji (`ts` to czas zdarzenia zapisany przy insercie).

Eksport dopisuje do poprzedniego pliku tylko wiersze z `id` większym niż
ostatni w pliku, gdy plik się zgadza z bazą: ostatnia linia to ten sam wiersz
(jedna serializacja) i liczba linii równa liczbie wierszy do jej `id`. Wtedy
wynik jest taki sam jak pełny zrzut. W przeciwnym razie (brak pliku, obca
treść, usunięta linia) robi się pełny zrzut CAŁEJ tabeli.

Gwarancja jest słabsza niż przy pełnym zrzucie za każdym razem: ręczna zmiana
środkowej linii bez zmiany liczby linii albo UPDATE eksportowanych kolumn
starych wierszy nie wywoła pełnego zrzutu. `dziennik_zdarzen` jest
append-only (`core.dziennik` nie eksportuje update/delete), więc to wyjątki
spoza programu.
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import zapisz_atomowo

_SELECT_WIERSZY = (
    "SELECT id, ts, operacja, encja, encja_id, command_id, source, reason, entity_id, dane_przed, dane_po "
    "FROM dziennik_zdarzen"
)


def _linia(w: sqlite3.Row) -> str:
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
    return json.dumps(rekord, ensure_ascii=False, sort_keys=True)


def _dopisywana_tresc(conn: sqlite3.Connection, sciezka: Path) -> tuple[bytes, int] | None:
    """Treść poprzedniego eksportu i `id` jej ostatniego wiersza, gdy da się do niej dopisać.

    `None`, gdy plik nie istnieje, nie kończy się znakiem nowej linii, jego ostatnia linia nie jest
    wierszem z bazy albo liczba linii nie zgadza się z liczbą wierszy do tego `id`."""
    try:
        dane = sciezka.read_bytes()
    except FileNotFoundError:
        return None
    if not dane.endswith(b"\n"):
        return None
    linie = dane[:-1].split(b"\n")
    try:
        ostatni_id = json.loads(linie[-1])["id"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(ostatni_id, int):
        return None
    wiersz = conn.execute(f"{_SELECT_WIERSZY} WHERE id = ?", (ostatni_id,)).fetchone()
    if wiersz is None or _linia(wiersz).encode("utf-8") != linie[-1]:
        return None
    (liczba,) = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE id <= ?", (ostatni_id,)).fetchone()
    if liczba != len(linie):
        return None
    return dane, ostatni_id


def eksportuj_dziennik_zdarzen(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    zachowana = _dopisywana_tresc(conn, sciezka)
    if zachowana is None:
        bufor = io.StringIO(newline="")
        wiersze = conn.execute(f"{_SELECT_WIERSZY} ORDER BY id").fetchall()
        tresc = b""
    else:
        tresc, ostatni_id = zachowana
        bufor = io.StringIO(newline="")
        wiersze = conn.execute(f"{_SELECT_WIERSZY} WHERE id > ? ORDER BY id", (ostatni_id,)).fetchall()
    for w in wiersze:
        bufor.write(_linia(w))
        bufor.write("\n")
    zapisz_atomowo(sciezka, tresc + bufor.getvalue().encode("utf-8"))
    return sciezka
