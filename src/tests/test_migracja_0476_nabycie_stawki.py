"""Migracja 0476: nabycie z UE z kilkoma stawkami i korekta nabycia.

Przebudowa `rejestr_vat_nabycie_towarow` stoi po 0356 i 0452, więc musi przenieść ich kolumny. Baza dostaje wiersz
zapisany po 0321 (środek trwały), potem po 0452 (udział pojazdu i wycofanie), a na końcu pełny zestaw migracji.
Kwoty: 1000 EUR po kursie 4,30 to 4300,00 zł netto, VAT 23 % to 989,00 zł. Dane fikcyjne."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot

_WIERSZ = {
    "okres": "2026-09",
    "rodzaj": "WNT",
    "kod_kraju_tin": "DE",
    "nr_kontrahenta": "123456789",
    "nazwa_kontrahenta": "Muster GmbH",
    "dowod": "DE-FV/2026/9",
    "data_wystawienia": "2026-09-10",
    "data_obowiazku": "2026-09-10",
    "waluta": "EUR",
    "kwota_waluty": "1000",
    "kurs": "4.30",
    "tabela_nbp": "175/A/NBP/2026",
    "netto_pln": "4300.00",
    "stawka_vat": "23",
    "podatek_pln": "989.00",
    "prawo_do_odliczenia": "pelne",
    "vat_do_odliczenia_pln": "989.00",
}


def _katalog_przed(tmp_path, numer: str):
    katalog = tmp_path / f"migracje_przed_{numer}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _wstaw(conn: sqlite3.Connection, **zmiany) -> int:
    wiersz = {**_WIERSZ, **zmiany}
    return conn.execute(
        f"INSERT INTO rejestr_vat_nabycie_towarow ({', '.join(wiersz)}) VALUES ({', '.join('?' * len(wiersz))})",
        list(wiersz.values()),
    ).lastrowid


def test_migracja_0476_zachowuje_kolumny_z_0321_0356_i_0452(tmp_path):
    conn = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(conn, katalog=_katalog_przed(tmp_path, "0356"))
        oznacz_podmiot(conn)
        srodek = _wstaw(conn, srodek_trwaly=1)
        conn.commit()

        db.migruj(conn, katalog=_katalog_przed(tmp_path, "0476"))
        wycofany = _wstaw(
            conn,
            dowod="DE-FV/2026/10",
            srodek_trwaly=0,
            udzial_pojazdu="nieznany",
            wycofane_dnia="2026-09-20",
            wycofane_uzasadnienie="pomyłka w kwocie",
        )
        usuniety = _wstaw(conn, dowod="DE-FV/2026/11", srodek_trwaly=0)
        conn.execute("DELETE FROM rejestr_vat_nabycie_towarow WHERE id = ?", (usuniety,))
        conn.commit()

        db.migruj(conn)

        kolumny = (
            "id, srodek_trwaly, udzial_pojazdu, wycofane_dnia, wycofane_uzasadnienie, vat_do_odliczenia_pln, "
            "koryguje_id"
        )
        wiersze = conn.execute(f"SELECT {kolumny} FROM rejestr_vat_nabycie_towarow ORDER BY id").fetchall()
        assert [tuple(w) for w in wiersze] == [
            (srodek, 1, None, None, None, "989.00", None),
            (wycofany, 0, "nieznany", "2026-09-20", "pomyłka w kwocie", "989.00", None),
        ]
        assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow WHERE entity_id = ''").fetchone()[0] == 0

        # Licznik id przeniesiony: id usuniętego wiersza nie wraca. Druga stawka tego samego dokumentu wchodzi.
        druga = _wstaw(conn, stawka_vat="5", podatek_pln="215.00", vat_do_odliczenia_pln="215.00", srodek_trwaly=1)
        assert druga == usuniety + 1
        # Ta sama stawka aktywnego dokumentu drugi raz nie wchodzi, a po wycofaniu wolno wpisać ją od nowa.
        with pytest.raises(sqlite3.IntegrityError):
            _wstaw(conn, srodek_trwaly=1)
        _wstaw(conn, dowod="DE-FV/2026/10", srodek_trwaly=0)
    finally:
        conn.close()
