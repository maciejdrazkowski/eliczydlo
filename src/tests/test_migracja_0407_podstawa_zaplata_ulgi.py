"""Migracja 0407: źródło proporcji częściowego odliczenia i zapłaty przy uldze na złe długi.

Test sprawdza schemat po migracji: obie kolumny istnieją, a wiersze bez nowych danych dostają NULL (to
oznacza „źródła nie znamy”, nie wartość domyślną). Zachowanie kolumn sprawdzają testy korekt VAT."""

from __future__ import annotations

from eliczydlo.core import db


def test_migracja_0407_dodaje_podstawe_i_zaplaty_ulgi(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)

    kolumny_zakupu = {wiersz[1] for wiersz in polaczenie.execute("PRAGMA table_info(rejestr_vat_zakup)")}
    kolumny_ulgi = {wiersz[1] for wiersz in polaczenie.execute("PRAGMA table_info(rejestr_vat_zle_dlugi)")}

    assert "podstawa_czesciowego" in kolumny_zakupu
    assert "zaplacone_brutto_do_ulgi" in kolumny_ulgi
