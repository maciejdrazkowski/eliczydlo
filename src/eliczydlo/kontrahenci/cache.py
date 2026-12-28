"""Cache adresów kontrahentów (tabela `kontrahenci_cache`, migracja
`0010_kontrahenci_cache.sql`).

Zasilana przez CLI `kontrahenci sprawdz {nip}` (dane z białej listy VAT,
źródło `kontrahenci.bialalista`). Odczytywana przez
`jpk.pkpir` przy generowaniu K_5B — krawędź `jpk -> kontrahenci` jest
jednostronna i WYŁĄCZNIE do odczytu: nic w tym module nie importuje
`eliczydlo.jpk`.

Program nigdy nie zgaduje adresu — brak wpisu w cache dla danego NIP-u
oznacza, że `jpk.pkpir` ma podnieść błąd i odmówić generowania pliku,
nie wstawiać treści zastępczej."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.core.transakcja import transakcja


@dataclass(frozen=True)
class KontrahentCache:
    nip: str
    nazwa: str | None
    adres: str
    data_zapisu: str
    #: Status VAT z białej listy na dzień zapisu (`WynikWeryfikacji.status_vat`,
    #: np. "Czynny", "Zwolniony") — kolumna dodana migracją 0012 (
    #:, ekran Kontrahenci). `None` dla wpisów zapisanych PRZED tą
    #: migracją, dla których program nie ma skąd odtworzyć tej wartości.
    status_vat: str | None = None
    #: Dzień ostatniego sprawdzenia statusu w wykazie (z `status_vat_dostawcy_na_dzien`); `None`, gdy nie było sprawdzenia.
    #: Tylko `wszyscy` go wypełnia, bo to on czyta historię.
    data_statusu: str | None = None


def zapisz(
    conn: sqlite3.Connection,
    *,
    nip: str,
    adres: str,
    nazwa: str | None = None,
    na_dzien: date | None = None,
    status_vat: str | None = None,
) -> None:
    """Zapisuje (UPSERT) adres i status VAT kontrahenta pod jego
    NIP-em — najnowszy zapis wypiera poprzedni, `kontrahenci_cache`
    trzyma jeden aktualny stan na NIP, nie historię.

    Ten zapis NIE jest niezależny od otaczającej transakcji, choć cache
    kusi, żeby taki był ("odpytanie białej listy nie powinno przepaść,
    gdy faktura się wycofa"). Rozważone i odrzucone z dwóch powodów:

    1. Niezależność musiałaby iść przez `conn.commit`, a ten kasuje
       savepointy SQLite — wołający, który trzyma otwarty blok
       `core.transakcja.transakcja`, straciłby możliwość wycofania
       CAŁEJ swojej operacji (`BazaError`). Cena za
       zachowanie jednego wiersza cache to porzucone w połowie
       księgowanie faktury.
    2. Drugie połączenie też nie: `BEGIN IMMEDIATE` wołającego trzyma
       blokadę pisarza przez całą transakcję, więc taki zapis kończy się
       `database is locked` (pomiar w docstringu `core.transakcja`).

    W praktyce nic nie ginie: jedyny produkcyjny wołający —
    `uslugi.kontrahenci.sprawdz_i_zapisz_cache` — robi zapytanie do
    białej listy i zapis cache jako samodzielną operację, poza
    jakąkolwiek transakcją faktury. Blok poniżej jest wtedy blokiem
    zewnętrznym i commituje od razu.
    """
    dzien = (na_dzien or date.today()).isoformat()
    with transakcja(conn):
        conn.execute(
            """
            INSERT INTO kontrahenci_cache (nip, nazwa, adres, data_zapisu, status_vat)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(nip) DO UPDATE SET
                nazwa = excluded.nazwa,
                adres = excluded.adres,
                data_zapisu = excluded.data_zapisu,
                status_vat = excluded.status_vat
            """,
            (nip, nazwa, adres, dzien, status_vat),
        )


def _z_wiersza(row: sqlite3.Row) -> KontrahentCache:
    return KontrahentCache(
        nip=row["nip"],
        nazwa=row["nazwa"],
        adres=row["adres"],
        data_zapisu=row["data_zapisu"],
        status_vat=row["status_vat"],
    )


def pobierz(conn: sqlite3.Connection, nip: str) -> KontrahentCache | None:
    """Zwraca wpis cache dla `nip` albo `None`, gdy kontrahent nie był
    jeszcze sprawdzony (`kontrahenci sprawdz {nip}`)."""
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT nip, nazwa, adres, data_zapisu, status_vat FROM kontrahenci_cache WHERE nip = ?",
        (nip,),
    ).fetchone()
    if row is None:
        return None
    return _z_wiersza(row)


def zapisz_status_na_dzien(
    conn: sqlite3.Connection,
    *,
    nip: str,
    dzien: date,
    status_vat: str,
    request_id: str | None,
) -> None:
    """Zapisuje odpowiedź wykazu o statusie VAT `nip` na `dzien` (tabela
    `status_vat_dostawcy_na_dzien`, migracja 0229). Każde zapytanie to osobny wiersz:
    `request_id` jest dowodem zapytania, więc nie wolno go kasować przy kolejnym."""
    with transakcja(conn):
        conn.execute(
            """
            INSERT INTO status_vat_dostawcy_na_dzien (nip, dzien, status_vat, request_id)
            VALUES (?, ?, ?, ?)
            """,
            (nip, dzien.isoformat(), status_vat, request_id),
        )


def status_na_dzien(conn: sqlite3.Connection, nip: str, dzien: date) -> str | None:
    """Status VAT z wykazu, jaki program ma na `dzien` dla `nip`: najnowsza odpowiedź na
    ten dzień. `None`, gdy nikt nie pytał wykazu o ten dzień: brak wiedzy, nie domysł."""
    wiersz = conn.execute(
        "SELECT status_vat FROM status_vat_dostawcy_na_dzien "
        "WHERE nip = ? AND dzien = ? ORDER BY id DESC LIMIT 1",
        (nip, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def wszyscy(conn: sqlite3.Connection) -> tuple[KontrahentCache, ...]:
    """Wszyscy kontrahenci w cache, posortowani po NIP-ie — ekran
    Kontrahenci GUI. Ten moduł
    trzyma jeden wiersz na NIP (najnowszy stan, patrz `zapisz`), więc
    to jest zarazem pełna lista i pełna historia, jaką program ma."""
    conn.row_factory = sqlite3.Row
    # Status i data sprawdzenia biorą się z historii `status_vat_dostawcy_na_dzien`, nie z wiersza cache: ręczny zapis
    # karty kontrahenta (`zapisz`) nadpisuje `data_zapisu`, a zapytanie wstecz nie może zastąpić świeższego stanu.
    wiersze = conn.execute(
        """
        SELECT k.nip, k.nazwa, k.adres, k.data_zapisu, h.status_vat, h.dzien AS data_statusu
          FROM kontrahenci_cache AS k
          LEFT JOIN status_vat_dostawcy_na_dzien AS h ON h.id = (
              SELECT s.id FROM status_vat_dostawcy_na_dzien AS s
               WHERE s.nip = k.nip
               ORDER BY s.dzien DESC, s.id DESC LIMIT 1)
         ORDER BY k.nip
        """
    ).fetchall()
    return tuple(
        KontrahentCache(
            nip=w["nip"],
            nazwa=w["nazwa"],
            adres=w["adres"],
            data_zapisu=w["data_zapisu"],
            status_vat=w["status_vat"],
            data_statusu=w["data_statusu"],
        )
        for w in wiersze
    )
