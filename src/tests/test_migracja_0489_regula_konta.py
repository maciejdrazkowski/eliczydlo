"""Migracja 0489 (reguła konta kosztu zakupu) na bazie z danymi sprzed niej.

0489 tworzy nową, pustą tabelę `regula_konta_zakupu` i wyzwalacz znacznika podmiotu. Nie zmienia
starych tabel, więc dekrety i zapisy zostają bit w bit takie same, a nowa tabela zaczyna się pusta.

Test podnosi bazę do 0488 (włącznie), zapisuje konto 402 i zatwierdzony dekret z dwoma zapisami, potem
stosuje 0489 i porównuje wiersze przed i po. Dane fikcyjne, kwoty w groszach.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_OKRES_ID = 1
_OSOBA = "Anna Testowa"
_DATA = "2027-03-10"


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _zasiej_stan_przed_0489(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO okres_obrotowy (id, nazwa, data_od, data_do) VALUES (?, '2027', '2027-01-01', '2027-12-31')",
        (_OKRES_ID,),
    )
    conn.executemany(
        "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, obowiazuje_od)"
        " VALUES (?, ?, ?, ?, ?, ?, '2027-01-01')",
        [
            ("130", "Rachunek bankowy", 1, "bilansowe", "Wn", None),
            ("200", "Rozrachunki z dostawcami", 2, "bilansowe", "dwustronne", None),
            ("402", "Usługi obce", 4, "wynikowe", "Wn", None),
        ],
    )
    dekret_id = conn.execute(
        "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, osoba_odpowiedzialna)"
        " VALUES (?, 1, ?, ?, 'Zakup usług od dostawcy', ?)",
        (_OKRES_ID, _DATA, _DATA, _OSOBA),
    ).lastrowid
    for lp, (konto, strona, grosze) in enumerate(
        [("402", "Wn", 100000), ("200", "Ma", 100000)], start=1
    ):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze) VALUES (?, ?, ?, ?, ?)",
            (dekret_id, lp, konto, strona, grosze),
        )
    conn.execute(
        "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = ? WHERE id = ?",
        (f"{_DATA}T08:00:00.000Z", dekret_id),
    )


def _stan_ksiegi(conn: sqlite3.Connection) -> tuple[list, list]:
    dekrety = conn.execute("SELECT * FROM dekret ORDER BY id").fetchall()
    zapisy = conn.execute("SELECT * FROM zapis ORDER BY id").fetchall()
    return dekrety, zapisy


def test_migracja_0489_nie_rusza_dekretow_i_zostawia_tabele_pusta(tmp_path):
    """Dekrety i zapisy sprzed 0489 zostają takie same, a nowa tabela jest pusta i przyjmuje poprawny wiersz."""
    # Bez pliku 0489 test przeszedłby po migracjach z numerem 0487 (zakres „do 0488” je obejmuje).
    assert (db.MIGRACJE_DIR / "0489_regula_konta_zakupu.sql").exists()
    conn = db.polacz(tmp_path / "przed_0489.db")
    try:
        db.migruj(conn, katalog=_migracje_do(tmp_path, "0488"))
        oznacz_podmiot(conn)
        _zasiej_stan_przed_0489(conn)
        conn.commit()
        dekrety_przed, zapisy_przed = _stan_ksiegi(conn)

        katalog = _migracje_do(tmp_path, "0489")
        db.migruj(conn, katalog=katalog)

        assert _stan_ksiegi(conn) == (dekrety_przed, zapisy_przed)
        assert conn.execute("SELECT COUNT(*) FROM regula_konta_zakupu").fetchone()[0] == 0
        conn.execute(
            "INSERT INTO regula_konta_zakupu (sprzedawca_nip, konto_numer, prawo_do_odliczenia)"
            " VALUES ('1111111111', '402', 'pelne')"
        )
        assert conn.execute("SELECT entity_id FROM regula_konta_zakupu").fetchone()[0] == NIP_TESTOWY
    finally:
        conn.close()
