"""Eksport deterministyczny `wyciag_pozycja` do `dane/eksport/` — 
zadanie, ten sam wzorzec co `rejestr_vat.eksport`/`kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez
timestampu generacji w treści)."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv, zapisz_atomowo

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
    "przydzialy",
)


def _pusty_gdy_none(wartosc: object) -> object:
    return "" if wartosc is None else wartosc


def _przydzialy_roku(conn: sqlite3.Connection, rok: int) -> dict[int, str]:
    """Przydziały rozdzielonych zapłat roku jako tekst w kolumnie `przydzialy`, np. `sprzedaz:12:1000.00;zakup:7:20.00`.

    Rozdział siedzi w dwóch tabelach przydziałów, a kolumny faktur w `wyciag_pozycja` są wtedy puste, więc plik
    wyglądałby jak nieprzypisany wyciąg. Jedno zapytanie UNION ALL zbiera obie tabele dla całego roku."""
    wzorzec = f"{rok}-%"
    wiersze = conn.execute(
        "SELECT pozycja_id, 'sprzedaz' AS typ, faktura_sprzedazy_id AS faktura_id, kwota_grosze "
        "FROM wyciag_pozycja_przypisanie "
        "WHERE pozycja_id IN (SELECT id FROM wyciag_pozycja WHERE data_waluty LIKE ?) "
        "UNION ALL "
        "SELECT pozycja_id, 'zakup', faktura_zakupu_id, kwota_grosze "
        "FROM wyciag_pozycja_przypisanie_zakup "
        "WHERE pozycja_id IN (SELECT id FROM wyciag_pozycja WHERE data_waluty LIKE ?) "
        "ORDER BY pozycja_id, faktura_id",
        (wzorzec, wzorzec),
    ).fetchall()
    grupy: dict[int, list[str]] = {}
    for pozycja_id, typ, faktura_id, kwota_grosze in wiersze:
        # Kwota w groszach jest dodatnia (CHECK w migracjach), więc zapis `zł.gr` robi się bez Decimal.
        grupy.setdefault(pozycja_id, []).append(f"{typ}:{faktura_id}:{kwota_grosze // 100}.{kwota_grosze % 100:02d}")
    return {pozycja_id: ";".join(czesci) for pozycja_id, czesci in grupy.items()}


def eksportuj_wyciagi(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    """`wyciagi-{rok}.csv` — wszystkie pozycje wyciągu, których data
    waluty przypada na `rok`, posortowane po dacie waluty i id (kolejność
    importu jako rozstrzygnięcie remisu przy tej samej dacie — zawsze
    ta sama dla tego samego stanu bazy, więc plik jest deterministyczny).

    Plik składa się w pamięci i zapisuje atomowo: zablokowany przez inny program (np. arkusz) albo przerwany zapis
    nie zostawia urwanego pliku. Błąd zapisu idzie do wołającego, który pokazuje go jako ostrzeżenie."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM wyciag_pozycja WHERE data_waluty >= ? AND data_waluty < ? ORDER BY data_waluty, id",
        (f"{rok}-01-01", f"{rok + 1}-01-01"),
    ).fetchall()
    przydzialy = _przydzialy_roku(conn, rok)

    bufor = io.StringIO()
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow(_POLA)
    for w in wiersze:
        wartosci = [_pusty_gdy_none(w[pole]) for pole in _POLA if pole != "przydzialy"]
        wartosci.append(przydzialy.get(w["id"], ""))
        writer.writerow(wartosci)
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka
