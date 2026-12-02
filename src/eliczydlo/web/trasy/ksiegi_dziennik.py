"""Dziennik księgowań (księgi handlowe) — odpowiednik
`gui/screens/ksiegi_dziennik.py`.

Tylko odczyt: `polecenia.pobierz_dziennik` — dziennik ostatniego okresu
obrotowego. Pusty `okres_nazwa` znaczy „nie ma żadnego okresu obrotowego”
(normalny stan świeżej spółki, nie awaria). Tor: księgi handlowe (KPiR: 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_dziennik", sciezka="/ksiegi/dziennik")

KOLUMNY = (
    Kolumna("numer", "Numer"),
    Kolumna("data_operacji", "Data operacji"),
    Kolumna("data_zaksiegowania", "Data zaksięgowania"),
    Kolumna("opis", "Opis"),
    Kolumna("status", "Status"),
    Kolumna("dokument", "Dokument"),
)


@router.get(EKRAN.sciezka)
def dziennik(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_dziennik(kon.cfg, kon.conn, kontekst=kon.kontekst("dziennik księgowań"))
        wiersze = [
            {
                "numer": w.numer,
                "data_operacji": w.data_operacji,
                "data_zaksiegowania": w.data_zaksiegowania,
                "opis": w.opis,
                "status": w.status,
                "dokument": w.dokument,
            }
            for w in dane.wiersze
        ]
        okres = f"{dane.okres_nazwa} ({dane.okres_zakres}), status: {dane.okres_status}" if dane.okres_nazwa else ""
    return strona_ekranu(request, kon, "ksiegi/dziennik.html", {"kolumny": KOLUMNY, "wiersze": wiersze, "okres": okres})
