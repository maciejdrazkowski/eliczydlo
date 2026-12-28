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
    """Wpis karty kontrahenta z `kontrahenci_cache`. Tabela wymaga adresu i daty zapisu, więc oba pola są zawsze napisami."""

    nip: str
    nazwa: str | None
    adres: str
    data_zapisu: str
    #: Status VAT z białej listy na dzień zapisu (`WynikWeryfikacji.status_vat`,
    #: np. "Czynny", "Zwolniony") — kolumna dodana migracją 0012 (
    #:, ekran Kontrahenci). `None` dla wpisów zapisanych PRZED tą
    #: migracją, dla których program nie ma skąd odtworzyć tej wartości.
    status_vat: str | None = None


@dataclass(frozen=True)
class KontrahentLista:
    """Wiersz listy kontrahentów (`wszyscy`): NIP z karty albo tylko z historii sprawdzeń.

    `adres` i `data_zapisu` są `None` dla NIP-u, który wykaz sprawdził, ale którego karty w programie nie ma
    (sprawdzenie bez adresu zapisuje tylko historię). `status_vat` to status z najnowszego sprawdzenia, a gdy go nie ma,
    ostatni znany status z karty (`kontrahenci_cache.status_vat`, zachowywany przy ręcznej edycji). `data_statusu` to dzień
    najnowszego sprawdzenia z historii; `None` oznacza, że daty nie ma, nawet gdy status z karty jest znany.
    """

    nip: str
    nazwa: str | None
    adres: str | None
    data_zapisu: str | None
    status_vat: str | None
    data_statusu: str | None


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


def wszyscy(conn: sqlite3.Connection) -> tuple[KontrahentLista, ...]:
    """Wszyscy kontrahenci znani programowi, posortowani po NIP-ie — ekran Kontrahenci GUI i strona.
    NIP-y z cache (karta) i z historii sprawdzeń (`status_vat_dostawcy_na_dzien`) w jednej liście; NIP z samej
    historii ma `adres` i `data_zapisu` równe `None`."""
    conn.row_factory = sqlite3.Row
    # Lista to suma NIP-ów z cache i z historii sprawdzeń: sprawdzenie bez adresu zapisuje tylko historię,
    # a gubienie go z listy oznaczałoby, że człowiek nie zobaczy wyniku, który program już ma.
    # Status i data pochodzą z najnowszego sprawdzenia; ręczny zapis karty nie zmienia ich.
    wiersze = conn.execute(
        """
        WITH nipy AS (
            SELECT nip FROM kontrahenci_cache
            UNION
            SELECT nip FROM status_vat_dostawcy_na_dzien
        )
        SELECT n.nip, k.nazwa, k.adres, k.data_zapisu, COALESCE(h.status_vat, k.status_vat) AS status_vat,
               h.dzien AS data_statusu
          FROM nipy AS n
          LEFT JOIN kontrahenci_cache AS k ON k.nip = n.nip
          LEFT JOIN status_vat_dostawcy_na_dzien AS h ON h.id = (
              SELECT s.id FROM status_vat_dostawcy_na_dzien AS s
               WHERE s.nip = n.nip
               ORDER BY s.dzien DESC, s.id DESC LIMIT 1)
         ORDER BY n.nip
        """
    ).fetchall()
    return tuple(
        KontrahentLista(
            nip=w["nip"],
            nazwa=w["nazwa"],
            adres=w["adres"],
            data_zapisu=w["data_zapisu"],
            status_vat=w["status_vat"],
            data_statusu=w["data_statusu"],
        )
        for w in wiersze
    )
