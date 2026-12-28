"""Migracja 0524: flaga rachunku VAT w kartotece rachunków bankowych."""

from eliczydlo.core import db


def test_migracja_0524_dodaje_flage_rachunku_vat_domyslnie_wylaczona(tmp_path):
    """Nowa baza ma kolumnę `rachunek_vat` NOT NULL z domyślną wartością 0 i CHECK na 0/1. Istniejące rachunki
    dostają 0, czyli przed migracją wszystkie są zwykłymi rachunkami bieżącymi, dopóki właściciel ich nie oznaczy."""
    conn = db.polacz(tmp_path / "rachunek_vat.db")
    try:
        db.migruj(conn)
        assert "0524_rachunek_bankowy_rachunek_vat" in db.zastosowane_migracje(conn)
        kolumny = {w[1]: w for w in conn.execute("PRAGMA table_info(rachunek_bankowy)").fetchall()}
        assert kolumny["rachunek_vat"][2] == "INTEGER"
        assert kolumny["rachunek_vat"][3] == 1
        assert str(kolumny["rachunek_vat"][4]) == "0"
    finally:
        conn.close()
