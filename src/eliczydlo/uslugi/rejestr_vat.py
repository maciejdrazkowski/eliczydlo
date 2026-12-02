"""Rejestr VAT: eksport audytowy na żądanie.

`rejestr_vat.eksport.eksportuj_sprzedaz`/`eksportuj_zakup` istniały
dotąd wyłącznie jako skutek uboczny `uslugi.eksport.eksportuj_po_zmianie`
— bez żadnej drogi, którą właściciel mógłby je odtworzyć NA ŻĄDANIE,
tak jak `kpir eksportuj *` i `bank eksportuj` już pozwalają. Ten
moduł jest tą drogą, wzorem `uslugi.bank.eksportuj_wyciagi`: czysty
re-eksport, bez `kontekst`, bez wpisu w dzienniku zdarzeń, bo to
zdeterminowane odtworzenie pliku z już zaksięgowanego stanu rejestru —
nie nowe zdarzenie księgowe.

Rejestr VAT dzieli się na lata TAK SAMO jak wyciągi bankowe (kolumna
`okres` w formacie 'RRRR-MM', jeden plik na rok) — inaczej niż trzy
eksporty KPIR z (`srodki_trwale`/`remanenty`/`zamkniecia`), które
nie znają pojęcia roku i eksportują całą tabelę naraz. Stąd tu sygnatura
`list[Path]`, nie `Path | None` z.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from eliczydlo.core.config import Konfiguracja


def _lata_w_rejestrze(conn: sqlite3.Connection, tabela: str) -> list[int]:
    """Lata obecne w `tabela.okres` ('RRRR-MM') — eksport regenerujemy
    dla każdego z nich osobno, wzorem `uslugi.bank._lata_w_wyciagach`."""
    rows = conn.execute(f"SELECT DISTINCT substr(okres, 1, 4) FROM {tabela}").fetchall()
    return sorted(int(r[0]) for r in rows if r[0])


def eksportuj_sprzedaz(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-sprzedaz-{rok}.csv` dla
    każdego roku obecnego w `rejestr_vat_sprzedaz`. Nic nie drukuje —
    wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_sprzedaz(conn, rok, eksport_dir / f"rejestr-vat-sprzedaz-{rok}.csv")
        for rok in _lata_w_rejestrze(conn, "rejestr_vat_sprzedaz")
    ]


def eksportuj_zakup(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-zakup-{rok}.csv` dla
    każdego roku obecnego w `rejestr_vat_zakup`. Nic nie drukuje —
    wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_zakup(conn, rok, eksport_dir / f"rejestr-vat-zakup-{rok}.csv")
        for rok in _lata_w_rejestrze(conn, "rejestr_vat_zakup")
    ]
