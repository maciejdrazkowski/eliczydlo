"""Migracja 0484 (znacznik `wymaga_odpowiedzi`) na bazie sprzed niej.

Backfill ustawia znacznik tylko wierszom, na których pytanie o charakter przychodu albo rok ujęcia kosztu
jeszcze nie padło z odpowiedzią. Reszta, w tym przychód z charakterem, koszt z rokiem i inne rodzaje, ma 0.
Stan 0483 buduje się wprost SQL-em, jak w teście migracji 0310. Okres zamknięty tu nie powstaje: wiersz
polityki rachunkowości wymagany przez `zamkniecie_okresu` nie jest odtwarzany ręcznie, a backfill nie czyta
zamknięcia (wyzwalacz w zamkniętym okresie testują `test_jpk_kr_pd` i `test_podatki_cit` przez prawdziwe
zamknięcie).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def test_backfill_ustawia_znacznik_tylko_wierszom_z_pytaniem(tmp_path: Path) -> None:
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=_migracje_do(tmp_path, "0483"))
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO okres_obrotowy (id, nazwa, data_od, data_do) VALUES (1, '2026', '2026-01-01', '2026-12-31')"
    )
    wiersze = [
        # (rodzaj, kwota_grosze, charakter, rok_ujecia_w_ksiegach, oczekiwany znacznik)
        ("przychod_niepodatkowy", 50000, None, None, 1),  # pytanie o charakter
        ("przychod_niepodatkowy", 50000, "trwaly", None, 0),  # odpowiedziany
        ("koszt_podatkowy_spoza_ksiag", 12300, None, None, 1),  # pytanie o rok
        ("koszt_podatkowy_spoza_ksiag", 12300, None, 2025, 0),  # odpowiedziany rokiem
        ("przychod_podatkowy_spoza_ksiag", 75025, None, None, 0),  # inny rodzaj
    ]
    for rodzaj, kwota, charakter, rok, _oczekiwany in wiersze:
        conn.execute(
            "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna,"
            " charakter, rok_ujecia_w_ksiegach) VALUES (1, '2026-06-30', ?, ?, 'Wpis sprzed 0484',"
            " 'art. 16 ust. 1 ustawy o CIT (dane testowe)', ?, ?)",
            (rodzaj, kwota, charakter, rok),
        )
    conn.commit()

    db.migruj(conn)

    otrzymane = [
        row[0]
        for row in conn.execute("SELECT wymaga_odpowiedzi FROM roznica_podatkowa ORDER BY id").fetchall()
    ]
    assert otrzymane == [w[4] for w in wiersze]
