"""Migracja 0501: kolumny kursu faktury pierwotnej na korekcie zakupu w walucie."""

import shutil
from pathlib import Path

from eliczydlo.core import db

_KOLUMNY = (
    "oryginal_kurs_pit",
    "oryginal_tabela_pit",
    "oryginal_kurs_vat",
    "oryginal_tabela_vat",
    "oryginal_data_kursu",
)


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def test_migracja_0501_dodaje_piec_kolumn_tekstowych_bez_wartosci(tmp_path):
    """Baza zamknięta na 0494 dostaje 0501: pięć kolumn TEXT NULL w `faktura_zakupu`. Przed migracją korekty mają
    te kolumny puste (NULL), więc przeliczają się po własnym kursie. Przed dodaniem pliku migracji test pada na pierwszej
    asercji, że plik istnieje.

    Wspólny bieg łączy gałęzie, więc po 0494 mogą być też migracje z innych gałęzi (np. 0499 i 0505). Oczekiwana
    lista to więc wszystkie migracje z katalogu o numerze większym niż 0494, w kolejności stosowania, a nie sztywne
    `[0501]`."""
    assert (db.MIGRACJE_DIR / "0501_kurs_oryginalu_korekty.sql").exists()
    conn = db.polacz(tmp_path / "przed_0501.db")
    try:
        db.migruj(conn, katalog=_migracje_do(tmp_path, "0494"))
        assert "0501_kurs_oryginalu_korekty" not in db.zastosowane_migracje(conn)

        oczekiwane = [plik.stem for plik in db.dostepne_migracje() if plik.stem[:4] > "0494"]
        assert "0501_kurs_oryginalu_korekty" in oczekiwane
        assert db.migruj(conn) == oczekiwane

        kolumny = {wiersz[1]: wiersz for wiersz in conn.execute("PRAGMA table_info(faktura_zakupu)").fetchall()}
        for nazwa in _KOLUMNY:
            assert nazwa in kolumny, nazwa
            assert kolumny[nazwa][2] == "TEXT"
            assert kolumny[nazwa][3] == 0
    finally:
        conn.close()
