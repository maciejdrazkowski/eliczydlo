"""Kopia ksiąg na dysku i `okno.toml` z sekcją `[okno.kopia]` dla testów trybu KOPIA.

Baza kopii powstaje z migracji programu, a metadane mają ten sam kształt, co zapisuje `strona/kopia.py`.
Dane są fikcyjne i leżą w katalogu tymczasowym.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

from tests.atrapy.kontekst import baza_testowa

POBRANO = "2026-12-31T10:00:00"
# NIP firmy, której config w testach wskazuje tę kopię
NIP_FIKCYJNY = "1122004005"


def zapisz_kopie(
    dane: Path,
    wiersze: tuple[tuple[str, str, str | None], ...] = (),
    przygotuj: Callable[[sqlite3.Connection], None] | None = None,
    nip: str = NIP_FIKCYJNY,
) -> Path:
    """Kopia w `dane/kopia` z wierszami plików `(klucz, nazwa, sciezka)` i `okno.toml` wskazującym na nią.

    `przygotuj` dostaje połączenie przed policzeniem sumy, bo zmiana po zapisie unieważniłaby kopię. Zwraca
    ścieżkę pliku kopii. Bez wierszy baza jest pusta, ale nadal czytelna.
    """
    katalog = dane / "kopia"
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "kopia.sqlite"
    conn = baza_testowa(plik)
    try:
        for klucz, nazwa, sciezka in wiersze:
            conn.execute(
                "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (klucz, nazwa, "application/pdf", sciezka, f"skrot-{klucz}", 3, "2026-12-31T14:15:00.000Z"),
            )
        if przygotuj is not None:
            przygotuj(conn)
        conn.commit()
    finally:
        conn.close()
    tresc = plik.read_bytes()
    (katalog / "kopia.json").write_text(
        json.dumps({"pobrano": POBRANO, "nip": nip, "sha256": hashlib.sha256(tresc).hexdigest(), "rozmiar": len(tresc)}),
        encoding="utf-8",
    )
    (dane / "okno.toml").write_text(
        f'[okno]\ntryb = "lokalny"\n\n[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = "h"\npolecenie = "p"\n'
        f'katalog = "{katalog}"\n',
        encoding="utf-8",
    )
    return plik
