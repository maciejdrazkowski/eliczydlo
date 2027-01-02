"""SQL wpłat na środki trwałe: koszt czynnych wpłat powiązanych z jednym składnikiem.

Zapis bez pozycji nie ma zatwierdzenia, a storno liczy się w sumie od razu. Wpłatę pomija się, gdy storno ją
odwraca, albo gdy cofnięcie wpłaty jest czynne. Wpłata cofnięta nie wchodzi do kosztów.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.kwoty import z_groszy


def suma_wplat_w_kosztach(conn: sqlite3.Connection, srodek_id: int) -> Decimal:
    """Suma kosztów czynnych, niecofniętych wpłat powiązanych z tym składnikiem. Bez wpłat wynosi 0."""
    (suma,) = conn.execute(
        "SELECT COALESCE(SUM(w.koszt_gr), 0) "
        f"FROM {sql_czynne('srodek_wplata')} AS w "
        "WHERE NOT EXISTS (SELECT 1 FROM srodek_wplata AS s WHERE s.koryguje_id = w.id AND s.rodzaj_zapisu = 'storno') "
        "AND w.rodzaj_zapisu <> 'storno' "
        "AND EXISTS (SELECT 1 FROM srodek_wplata_powiazanie AS p "
        "WHERE p.srodek_wplata_id = w.id AND p.srodek_trwaly_id = ? AND p.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM srodek_wplata_powiazanie AS x WHERE x.cofa_id = p.id)) "
        "AND NOT EXISTS (SELECT 1 FROM srodek_wplata_cofniecie AS c WHERE c.srodek_wplata_id = w.id "
        "AND c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM srodek_wplata_cofniecie AS x WHERE x.cofa_id = c.id))",
        (srodek_id,),
    ).fetchone()
    return z_groszy(int(suma))
