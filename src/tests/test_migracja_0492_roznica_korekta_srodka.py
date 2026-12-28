"""Migracja 0492 (korekta wartości środka z różnicy kursowej) na bazie z danymi sprzed niej.

0492 dodaje dwie kolumny do `roznica_kursowa`. Stare wiersze dostają NULL (żadnej korekty nie było), a dane w pozostałych
kolumnach zostają bit w bit takie same. Test podnosi bazę do 0489, zapisuje zapłatę z wierszem różnicy, stosuje 0492
i porównuje wiersze przed i po. Dane fikcyjne, kwoty w złotych z groszami.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot
from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna, _pozycja, _rachunek, _srodek_przyjety


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _roznice_bez_nowych_kolumn(conn: sqlite3.Connection) -> list[tuple]:
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT id, pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, kwota_waluty, "
            "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id "
            "FROM roznica_kursowa ORDER BY id"
        )
    ]


def _korekty(conn: sqlite3.Connection) -> list[tuple]:
    return [tuple(w) for w in conn.execute("SELECT korekta_srodka, korekta_srodka_id FROM roznica_kursowa ORDER BY id")]


def test_migracja_0492_dodaje_korekte_srodka_i_zostawia_stare_wiersze(tmp_path):
    """Zapłata sprzed 0492 z różnicą zostaje bit w bit taka sama, a jej korekta środka jest pusta. Nowy wiersz przyjmuje
    kwotę korekty i id środka."""
    # Bez pliku 0492 test przeszedłby po migracjach z numerem 0489 (zakres „do 0492” je obejmuje).
    assert (db.MIGRACJE_DIR / "0492_roznica_korekta_srodka.sql").exists()
    conn = db.polacz(tmp_path / "przed_0492.db")
    try:
        db.migruj(conn, katalog=_migracje_do(tmp_path, "0489"))
        oznacz_podmiot(conn)
        _rachunek(conn, "PL1", "EUR")
        faktura_id = _faktura_zakupu_zagraniczna(conn)
        pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")
        conn.execute(
            "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, data_platnosci, kwota_waluty, "
            "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
            "VALUES (?, ?, '2026-10-12', '180.00', '775.80', '765.00', '4.2500', NULL)",
            (pozycja_id, faktura_id),
        )
        conn.commit()
        przed = _roznice_bez_nowych_kolumn(conn)

        db.migruj(conn, katalog=_migracje_do(tmp_path, "0492"))

        assert _roznice_bez_nowych_kolumn(conn) == przed
        assert _korekty(conn) == [(None, None)]

        srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12")
        conn.execute(
            "UPDATE roznica_kursowa SET korekta_srodka = '7.20', korekta_srodka_id = ? WHERE pozycja_id = ?",
            (srodek_id, pozycja_id),
        )
        conn.commit()
        assert _korekty(conn) == [("7.20", srodek_id)]
    finally:
        conn.close()
