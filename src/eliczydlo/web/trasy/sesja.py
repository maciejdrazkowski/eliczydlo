"""Podtrzymanie sesji przy pisaniu w formularzu.

Trasa nic nie robi. Straż sesji (`zaleznosci.straz_sesji`) odnotowuje aktywność każdego żądania poza odpytywaniem
zadania, a straż CSRF sprawdza token formularza. `ui.js` zgłasza `POST /sesja/aktywna` najwyżej co 5 minut pisania,
więc karta z wpisywanymi danymi nie wygasa po 30 minutach bezczynności. Limit 12 h od logowania zostaje bez zmian
(`auth.polityka.SESJA_MAKS`).
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import Response

router = APIRouter()


@router.post("/sesja/aktywna")
def aktywna_sesja() -> Response:
    return Response(status_code=204)
