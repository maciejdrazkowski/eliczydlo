"""Faktury sprzedaży do testów: szkic, zatwierdzenie i odrzucona próba wysyłki. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3

CHWILA = "2026-12-31T21:30:00.000Z"

# Pola potrzebne każdemu szkicowi: NOT NULL bez wartości domyślnej i zerowe flagi.
_PODSTAWA: dict[str, int | str | None] = {
    "sprzedawca_nip": "1234563218",
    "nabywca_rodzaj_id": "nip",
    "nabywca_kraj": "PL",
    "waluta": "PLN",
    "tryb_vat": "vat",
    "usluga_budowlana": 0,
    "usluga_okresowa": 0,
    "faktura_do_paragonu": 0,
    "posrednik": 0,
    "potwierdzenie_wywozu": 0,
    "potwierdzono_9a": 0,
    "sumy_z_pozycji": 0,
    "utworzono": CHWILA,
}


def wstaw(conn: sqlite3.Connection, tabela: str, pola: dict[str, int | str | None]) -> int:
    kolumny = ", ".join(pola)
    znaki = ", ".join("?" for _ in pola)
    kursor = conn.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(pola.values()))
    return int(kursor.lastrowid or 0)


def szkic_sprzedazy(conn: sqlite3.Connection) -> int:
    return wstaw(conn, "faktura_sprzedazy", {"seria": "FV", "rodzaj": "VAT", **_PODSTAWA})


def zatwierdz_sprzedaz(conn: sqlite3.Connection, faktura_id: int) -> None:
    # Zatwierdzenie bez pozycji odpada (trigger `baza.zapis_pusty`), więc dokładamy jedną pozycję.
    wstaw(
        conn,
        "faktura_sprzedazy_pozycja",
        {"faktura_id": faktura_id, "czesc": "pozycja", "lp": 1, "stawka": "23", "zalacznik_15": 0, "utworzono": CHWILA},
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET rok = 2026, nr_w_roku = 1, numer = 'FV/1/2026', "
        "data_wystawienia = '2026-03-01', sposob = 'KSEF', wylaczenie = 'BRAK', dokument_kasowy = 'NIE', "
        "zatwierdzono = ? WHERE id = ?",
        (CHWILA, faktura_id),
    )


def odrzuc_ostatnia_probe(conn: sqlite3.Connection, faktura_id: int) -> None:
    # Próba wysyłki z wynikiem `odrzucone` zamyka się w jednym UPDATE: wynik i czas zakończenia.
    wysylka = {
        "id_polecenia": "d" * 32,
        "kanal": "KSEF",
        "srodowisko": "prod",
        "rozpoczeto": CHWILA,
        "utworzono": CHWILA,
        "faktura_sprzedazy_id": faktura_id,
    }
    wysylka_id = wstaw(conn, "wysylka", wysylka)
    conn.execute("UPDATE wysylka SET zakonczono = ?, wynik = 'odrzucone' WHERE id = ?", (CHWILA, wysylka_id))
