"""SQL okresu rozliczeniowego VAT: dni powstania obowiązku przy imporcie towarów z art. 33a.

Wpisy i ich kwoty tworzy ewidencja VAT (`baza_wpis`, migracja 0005). Czynny wpis to wpis zatwierdzony,
który nie jest storno i którego nie cofnął storno. Ten sam warunek stosuje `baza_wpis`.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.silnik.baza.odczyt import sql_czynne

_RODZAJ_IMPORTU = "import_towarow"
_POLE_IMPORTU = "K_25"
# Kopia warunku `_CZYNNY` z `baza_wpis`: wpis nie jest storno i żaden storno go nie cofnął.
_CZYNNY = (
    "w.rodzaj_zapisu <> 'storno' AND NOT EXISTS "
    "(SELECT 1 FROM vat_wpis c WHERE c.koryguje_id = w.id AND c.rodzaj_zapisu = 'storno')"
)


def okna_vat(conn: sqlite3.Connection) -> tuple[tuple[date, str], ...]:
    # Początki okien profilu VAT ze statusem, od najwcześniejszego. Okna nie nachodzą na siebie, więc wystarczy sortowanie po dacie.
    wiersze: list[tuple[str, str]] = conn.execute("SELECT od, status FROM profil_vat ORDER BY od").fetchall()
    return tuple((date.fromisoformat(od), status) for od, status in wiersze)


def importy_33a(conn: sqlite3.Connection) -> tuple[date, ...]:
    # Dzień powstania obowiązku z pola K_25 wpisu importu. Gdy go brak, bierze się pierwszy dzień miesiąca wpisu.
    # Rodzaj zapisany jest małymi literami, tak jak go zapisuje `baza_wpis.naglowek`.
    wiersze: list[tuple[str, str | None]] = conn.execute(
        f"SELECT w.okres, w.data_obowiazku FROM {sql_czynne('vat_wpis')} AS w "
        "JOIN vat_wpis_kwota AS k ON k.wpis_id = w.id "
        f"WHERE w.rodzaj = ? AND k.pole = ? AND {_CZYNNY} ORDER BY w.id",
        (_RODZAJ_IMPORTU, _POLE_IMPORTU),
    ).fetchall()
    return tuple(
        date.fromisoformat(data) if data is not None else date(int(okres[:4]), int(okres[5:7]), 1)
        for okres, data in wiersze
    )
