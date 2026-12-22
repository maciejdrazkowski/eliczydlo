"""Eksporty deterministyczne `rejestr_vat_sprzedaz`/`rejestr_vat_zakup` do
`dane/eksport/` — zadanie, ten sam wzorzec co `kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez timestampu
generacji w treści)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv

_POLA_SPRZEDAZ: tuple[str, ...] = (
    "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
    "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
    "typ_dokumentu",
    "gtu_01", "gtu_02", "gtu_03", "gtu_04", "gtu_05", "gtu_06", "gtu_07",
    "gtu_08", "gtu_09", "gtu_10", "gtu_11", "gtu_12", "gtu_13", "tp",
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22",
)

_POLA_ZAKUP: tuple[str, ...] = (
    "okres", "faktura_zakupu_id", "nr_dostawcy", "nazwa_dostawcy", "dowod_zakupu",
    "data_zakupu", "data_wplywu", "nr_ksef", "off", "dokument_zakupu", "imp",
    "prawo_do_odliczenia", "proporcja_odliczenia", "srodek_trwaly",
    "k_40", "k_41", "k_42", "k_43",
)


def _pusty_gdy_none(wartosc: object) -> object:
    return "" if wartosc is None else wartosc


def _eksportuj(
    conn: sqlite3.Connection, wiersze: list[sqlite3.Row], pola: tuple[str, ...], sciezka: Path
) -> Path:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerow(pola)
        for w in wiersze:
            writer.writerow([_pusty_gdy_none(w[pole]) for pole in pola])
    return sciezka


def eksportuj_sprzedaz(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE okres LIKE ? "
        "ORDER BY okres, faktura_sprzedazy_id",
        (f"{rok}-%",),
    ).fetchall()
    return _eksportuj(conn, wiersze, _POLA_SPRZEDAZ, sciezka)


def eksportuj_sprzedaz_okres(conn: sqlite3.Connection, okres: str, sciezka: Path) -> Path:
    """Jeden miesiąc (`okres` = `RRRR-MM`) — teka dla księgowej.
    Kolumny i porządek identyczne jak w eksportzie rocznym."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE okres = ? "
        "ORDER BY okres, faktura_sprzedazy_id",
        (okres,),
    ).fetchall()
    return _eksportuj(conn, wiersze, _POLA_SPRZEDAZ, sciezka)


def eksportuj_zakup(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE okres LIKE ? "
        "ORDER BY okres, faktura_zakupu_id",
        (f"{rok}-%",),
    ).fetchall()
    return _eksportuj(conn, wiersze, _POLA_ZAKUP, sciezka)


def eksportuj_zakup_okres(conn: sqlite3.Connection, okres: str, sciezka: Path) -> Path:
    """Jeden miesiąc (`okres` = `RRRR-MM`) — teka dla księgowej."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE okres = ? "
        "ORDER BY okres, faktura_zakupu_id",
        (okres,),
    ).fetchall()
    return _eksportuj(conn, wiersze, _POLA_ZAKUP, sciezka)


def eksportuj_wszystko(conn: sqlite3.Connection, katalog_eksport: Path, rok: int) -> list[Path]:
    return [
        eksportuj_sprzedaz(conn, rok, katalog_eksport / f"rejestr-vat-sprzedaz-{rok}.csv"),
        eksportuj_zakup(conn, rok, katalog_eksport / f"rejestr-vat-zakup-{rok}.csv"),
    ]
