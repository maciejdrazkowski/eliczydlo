"""Przypomnienie o informacji o cenach transferowych (TPR) w terminarzu
toru JDG/PIT.

Reguła: w roku R istnieje co najmniej jeden wiersz `rejestr_vat_sprzedaz`
ze znacznikiem `tp = 1` (nabywca powiązany) → pozycja z terminem
30.11.R+1. Brak takiego wiersza → pozycji nie ma. Spółka (CIT, inna
podstawa) nie dostaje nic. Podstawa prawna i zastrzeżenia: komentarz przy
`terminarz.model.tpr_jdg`. Rok bierze się z `okres` wiersza (rok
obowiązku podatkowego wg daty sprzedaży). Wiersze faktur korygujących
(`faktura_sprzedazy.koryguje_fakture_id`) są pomijane: korekta dziedziczy
`tp` z faktury korygowanej, ale przy `TypKorekty` = 2 dostaje okres z daty
wystawienia korekty, więc korekta wystawiona w styczniu R+1 wskazałaby
rok R+1, w którym sprzedaży TP nie było. Rok R niesie wiersz faktury
pierwotnej.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.core.config import Konfiguracja
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

__all__ = ["lata_ze_znacznikiem_tp", "terminy_tpr"]


def lata_ze_znacznikiem_tp(conn: sqlite3.Connection) -> list[int]:
    """Lata (rosnąco), w których sprzedaż ma choć jeden wiersz z `tp = 1`
    faktury innej niż korygująca."""
    wiersze = conn.execute(
        "SELECT DISTINCT substr(r.okres, 1, 4) FROM rejestr_vat_sprzedaz r "
        "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
        "WHERE r.tp = 1 AND f.koryguje_fakture_id IS NULL ORDER BY 1"
    ).fetchall()
    return [int(w[0]) for w in wiersze]


def terminy_tpr(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy TPR (data ustawowa, opis) dla `terminarz.najblizsze(
    terminy_jednorazowe=...)`; puste dla spółki i dla JDG bez znacznika
    TP. Terminy już minięte odfiltruje `najblizsze`, tu nie."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return []
    return terminarz_model.tpr_jdg(lata_ze_znacznikiem_tp(conn))
