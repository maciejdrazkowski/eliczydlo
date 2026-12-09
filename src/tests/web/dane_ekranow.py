"""Dane testowe (zamknięcia, rok, środki trwałe, remanenty, JPK): zasiewanie
piaskownicy przez ten sam kod domenowy, którego używa produkcja."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku

ROK = 2026


def liczba(conn: sqlite3.Connection, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def wpis_kosztowy(conn: sqlite3.Connection, miesiac: str, rok: int = ROK) -> None:
    """Jeden wpis KPiR (dowód wewnętrzny) w miesiącu `miesiac` (`RRRR-MM`).

    Kol. 12 = 100 zł, kol. 16 = kol. 14 + kol. 15 = 0 (`kpir.kolumny.waliduj_razem_wydatki`).
    """
    lp = conn.execute("SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa, kol7_adres, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi, zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1', 'wpis testowy', 0, 0, 0, 100, 0, 0, 0, 0,
                  0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (rok, lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()


def rok_gotowy_do_zamkniecia(conn: sqlite3.Connection, rok: int = ROK) -> None:
    """Rok kompletny wg bramki zamknięcia: oba remanenty, wpis w styczniu, dwanaście miesięcy zamkniętych."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    wpis_kosztowy(conn, f"{rok}-01", rok)
    for numer in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{rok}-{numer:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))
