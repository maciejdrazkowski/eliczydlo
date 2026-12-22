"""Eksport deterministyczny `wyciag_pozycja` do `dane/eksport/` — 
zadanie, ten sam wzorzec co `rejestr_vat.eksport`/`kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez
timestampu generacji w treści)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv

_POLA: tuple[str, ...] = (
    "id",
    "rachunek_wlasny",
    "data_waluty",
    "data_ksiegowania",
    "kwota",
    "saldo_po",
    "opis",
    "kontrahent_nazwa",
    "kontrahent_rachunek",
    "nr_referencyjny_banku",
    "zrodlo_pliku",
    "typ_zrodla",
    "faktura_sprzedazy_id",
    "faktura_zakupu_id",
    "pewnosc_dopasowania",
)


def _pusty_gdy_none(wartosc: object) -> object:
    return "" if wartosc is None else wartosc


def eksportuj_wyciagi(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    """`wyciagi-{rok}.csv` — wszystkie pozycje wyciągu, których data
    waluty przypada na `rok`, posortowane po dacie waluty i id (kolejność
    importu jako rozstrzygnięcie remisu przy tej samej dacie — zawsze
    ta sama dla tego samego stanu bazy, więc plik jest deterministyczny)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM wyciag_pozycja WHERE data_waluty LIKE ? ORDER BY data_waluty, id",
        (f"{rok}-%",),
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerow(_POLA)
        for w in wiersze:
            writer.writerow([_pusty_gdy_none(w[pole]) for pole in _POLA])
    return sciezka
