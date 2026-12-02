"""Plan kont (księgi handlowe) — odpowiednik `gui/screens/ksiegi_plan_kont.py`.

Tylko odczyt: `polecenia.pobierz_plan_kont` — plan w całości, także konta
zamknięte (data zamknięcia w osobnej kolumnie). Ekran istnieje wyłącznie
dla podmiotu na księgach handlowych (`otworz(request, EKRAN)` daje 404
dla KPiR — rozgałęzienie robi `ekrany.dostepny`, reguły 6 i 13).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_plan_kont", sciezka="/ksiegi/plan-kont")

KOLUMNY = (
    Kolumna("numer", "Numer"),
    Kolumna("nazwa", "Nazwa"),
    Kolumna("zespol", "Zespół"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("typ_salda", "Typ salda"),
    Kolumna("jpk_kr", "Znacznik JPK_KR"),
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
)


@router.get(EKRAN.sciezka)
def plan_kont(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        plan = polecenia.pobierz_plan_kont(kon.cfg, kon.conn, kontekst=kon.kontekst("plan kont"))
        wiersze = [
            {
                "numer": k.numer,
                "nazwa": k.nazwa,
                "zespol": k.zespol,
                "rodzaj": k.rodzaj,
                "typ_salda": k.typ_salda,
                "jpk_kr": k.znacznik_jpk_kr,
                "od": k.obowiazuje_od,
                "do": k.obowiazuje_do,
            }
            for k in plan
        ]
    return strona_ekranu(request, kon, "ksiegi/plan_kont.html", {"kolumny": KOLUMNY, "wiersze": wiersze})
