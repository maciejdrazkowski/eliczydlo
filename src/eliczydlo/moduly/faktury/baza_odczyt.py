"""Zapytania SQL o liczby faktur i o wpisy do dokumentów.

Czytają `faktura_sprzedazy`, `faktura_zakupu`, `kontrahent` i `wysylka`, niczego nie zapisują i oddają wiersze SQL.
Zamianę na typy robi `usluga_odczyt.py`.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu
from eliczydlo.silnik.okres import Okres


def _identyfikator(kraj: str, numer: str) -> str:
    # Postać jak w kartotece kontrahentów: kod kraju i numer wielkimi literami, bez spacji.
    # Numer, który już zaczyna się kodem kraju, nie dostaje go drugi raz.
    znormalizowany = f"UPPER(REPLACE({numer}, ' ', ''))"
    kod = f"UPPER({kraj})"
    return (
        f"CASE WHEN SUBSTR({znormalizowany}, 1, LENGTH({kod})) = {kod} "
        f"THEN {znormalizowany} ELSE {kod} || {znormalizowany} END"
    )


# Ostatnia próba odrzucona znaczy, że faktura do KSeF nie weszła, więc nie jest czynna. Zastępcza liczy się sama.
_SPRZEDAZ_NIE_ODRZUCONA = (
    "COALESCE((SELECT w.wynik FROM wysylka AS w WHERE w.faktura_sprzedazy_id = f.id "
    "ORDER BY w.id DESC LIMIT 1), '') <> 'odrzucone'"
)

# Test i demo to nie prawdziwe faktury, więc nie wchodzą do liczb, wyszukiwania ani stanu wystawienia. Tak jak sprzedaż w usługi.
_PROD_SPRZEDAZ = "(f.srodowisko IS NULL OR f.srodowisko = 'prod')"
_PROD_ZAKUP = "(z.srodowisko IS NULL OR z.srodowisko = 'prod')"

# Jedno zapytanie dla wszystkich kontrahentów: kartoteka plus ci z faktur w dowolnym roku.
# Szkic i faktura w innym okresie dają zera, a kontrahent bez zatwierdzonej faktury nie jest nabywcą ani dostawcą.
_LICZBY_SQL = f"""
WITH sprzedaz AS (
    SELECT {_identyfikator("f.nabywca_kraj", "f.nabywca_numer")} AS identyfikator,
        f.data_wystawienia AS dzien, f.zatwierdzono IS NOT NULL AS zatwierdzona
    FROM faktura_sprzedazy AS f
    WHERE f.nabywca_numer IS NOT NULL AND {_PROD_SPRZEDAZ} AND {_SPRZEDAZ_NIE_ODRZUCONA}
),
zakup AS (
    SELECT {_identyfikator("z.sprzedawca_kraj", "z.sprzedawca_identyfikator")} AS identyfikator,
        z.data_wystawienia AS dzien, z.zatwierdzono IS NOT NULL AS zatwierdzona
    FROM faktura_zakupu AS z
    WHERE z.sprzedawca_identyfikator IS NOT NULL AND z.anulowano IS NULL AND {_PROD_ZAKUP}
),
identyfikatory AS (
    SELECT identyfikator FROM kontrahent
    UNION SELECT identyfikator FROM sprzedaz
    UNION SELECT identyfikator FROM zakup
)
SELECT i.identyfikator AS identyfikator,
    (SELECT COUNT(*) FROM sprzedaz AS s
        WHERE s.identyfikator = i.identyfikator AND s.zatwierdzona AND s.dzien BETWEEN ? AND ?) AS sprzedaz,
    (SELECT COUNT(*) FROM zakup AS z
        WHERE z.identyfikator = i.identyfikator AND z.zatwierdzona AND z.dzien BETWEEN ? AND ?) AS zakup,
    EXISTS (SELECT 1 FROM sprzedaz AS s WHERE s.identyfikator = i.identyfikator AND s.zatwierdzona) AS nabywca,
    EXISTS (SELECT 1 FROM zakup AS z WHERE z.identyfikator = i.identyfikator AND z.zatwierdzona) AS dostawca
FROM identyfikatory AS i
ORDER BY i.identyfikator
"""


def liczby_wiersze(conn: sqlite3.Connection, okres: Okres) -> tuple[sqlite3.Row, ...]:
    """Liczby faktur wszystkich kontrahentów w jednym zapytaniu. Data wystawienia wybiera okres, włącznie z końcem."""
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    od, do = okres.od.isoformat(), okres.do.isoformat()
    return tuple(kursor.execute(_LICZBY_SQL, (od, do, od, do)).fetchall())


_ZRODLO_SPRZEDAZY = f"""
SELECT f.id AS wiersz_id, COALESCE(f.numer, '') AS numer,
    COALESCE(NULLIF(f.nabywca_nazwa, ''), {_identyfikator("f.nabywca_kraj", "f.nabywca_numer")}, '') AS opis,
    f.data_wystawienia AS dzien, f.brutto_gr AS brutto_gr, f.zatwierdzono IS NOT NULL AS zaksiegowany
FROM faktura_sprzedazy AS f
WHERE {_PROD_SPRZEDAZ} AND {_SPRZEDAZ_NIE_ODRZUCONA}
"""

_ZRODLO_ZAKUPU = f"""
SELECT z.id AS wiersz_id, z.numer AS numer,
    COALESCE(NULLIF(z.sprzedawca_nazwa, ''), {_identyfikator("z.sprzedawca_kraj", "z.sprzedawca_identyfikator")}, '') AS opis,
    z.data_wystawienia AS dzien, z.brutto_gr AS brutto_gr, z.zatwierdzono IS NOT NULL AS zaksiegowany
FROM faktura_zakupu AS z
WHERE z.anulowano IS NULL AND {_PROD_ZAKUP}
"""


def _zrodlo(cel: CelDokumentu) -> str:
    if cel is CelDokumentu.FAKTURA_SPRZEDAZY:
        return _ZRODLO_SPRZEDAZY
    if cel is CelDokumentu.FAKTURA_ZAKUPU:
        return _ZRODLO_ZAKUPU
    raise ValueError(f"Wpisy typu {cel.value} czyta inny krok: błąd programu.")


def wpisy_wiersze(
    conn: sqlite3.Connection,
    cel: CelDokumentu,
    *,
    tekst: str | None,
    kwota_gr: int | None,
    dzien: date | None,
    limit: int,
    wiersz_id: int | None = None,
) -> tuple[sqlite3.Row, ...]:
    """Czynne dokumenty tego celu, uszeregowane: numer równy, numer zawiera tekst, kwota, dni, id.

    Nic nie odfiltrowuje kandydatów poza wycofanymi i odrzuconymi. Brak kryterium nie zmienia kolejności reszty.
    Szkic ma numer pusty i `zaksiegowany` równe fałsz.
    """
    warunki: list[str] = []
    parametry: list[object] = []
    if wiersz_id is not None:
        warunki.append("s.wiersz_id = ?")
        parametry.append(wiersz_id)
    porzadek: list[str] = []
    if tekst is not None:
        porzadek.append("CASE WHEN s.numer = ? THEN 0 ELSE 1 END")
        parametry.append(tekst)
        porzadek.append("CASE WHEN INSTR(s.numer, ?) > 0 THEN 0 ELSE 1 END")
        parametry.append(tekst)
    if kwota_gr is not None:
        # Szkic bez kwoty idzie na koniec, bo jego różnica kwoty nie istnieje.
        porzadek.append("s.brutto_gr IS NULL")
        porzadek.append("ABS(s.brutto_gr - ?)")
        parametry.append(kwota_gr)
    if dzien is not None:
        porzadek.append("s.dzien IS NULL")
        porzadek.append("ABS(JULIANDAY(s.dzien) - JULIANDAY(?))")
        parametry.append(dzien.isoformat())
    porzadek.append("s.wiersz_id")
    sql = f"SELECT s.* FROM ({_zrodlo(cel)}) AS s"
    if warunki:
        sql += " WHERE " + " AND ".join(warunki)
    sql += " ORDER BY " + ", ".join(porzadek) + " LIMIT ?"
    parametry.append(limit)
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return tuple(kursor.execute(sql, tuple(parametry)).fetchall())


def wystawiona(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura sprzedaży o tym numerze jest zatwierdzona i jej ostatnia próba nie jest odrzucona.

    Szkic nie ma `zatwierdzono`, więc odpada. Wycofania dla sprzedaży nie ma w schemacie.
    """
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM faktura_sprzedazy AS f WHERE f.id = ? AND f.zatwierdzono IS NOT NULL AND {_PROD_SPRZEDAZ} AND {_SPRZEDAZ_NIE_ODRZUCONA}",
        (faktura_id,),
    ).fetchone()
    return wiersz is not None

