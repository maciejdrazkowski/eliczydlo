"""Obroty i salda (księgi handlowe) — odpowiednik
`gui/screens/ksiegi_obroty_salda.py`.

Tylko odczyt: `polecenia.pobierz_obroty_i_salda` (kwoty przychodzą z
adaptera jako gotowe napisy, wiersz sum też; strona niczego nie sumuje).
Niezgodność zestawienia (`zgadza_sie=False`) to werdykt do pokazania, nie
wyjątek. Tor: księgi handlowe (KPiR: 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_obroty_salda", sciezka="/ksiegi/obroty-salda")

KOLUMNY = (
    Kolumna("konto", "Konto"),
    Kolumna("nazwa", "Nazwa"),
    Kolumna("bo_wn", "BO Wn", liczba=True),
    Kolumna("bo_ma", "BO Ma", liczba=True),
    Kolumna("obroty_wn", "Obroty Wn", liczba=True),
    Kolumna("obroty_ma", "Obroty Ma", liczba=True),
    Kolumna("saldo_wn", "Saldo Wn", liczba=True),
    Kolumna("saldo_ma", "Saldo Ma", liczba=True),
)


def _wiersz(w: object) -> dict[str, str]:
    return {
        "konto": w.konto_numer,  # type: ignore[attr-defined]
        "nazwa": w.konto_nazwa,  # type: ignore[attr-defined]
        "bo_wn": w.bo_wn,  # type: ignore[attr-defined]
        "bo_ma": w.bo_ma,  # type: ignore[attr-defined]
        "obroty_wn": w.obroty_wn,  # type: ignore[attr-defined]
        "obroty_ma": w.obroty_ma,  # type: ignore[attr-defined]
        "saldo_wn": w.saldo_wn,  # type: ignore[attr-defined]
        "saldo_ma": w.saldo_ma,  # type: ignore[attr-defined]
    }


@router.get(EKRAN.sciezka)
def obroty_salda(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_obroty_i_salda(kon.cfg, kon.conn, kontekst=kon.kontekst("obroty i salda"))
        wiersze = [_wiersz(w) for w in dane.wiersze]
        if dane.sumy is not None:
            wiersze.append(_wiersz(dane.sumy))
        okres = f"{dane.okres_nazwa} (na dzień {dane.na_dzien})" if dane.okres_nazwa else ""
        liczba_kont = len(dane.wiersze)
        zgadza_sie = dane.zgadza_sie
    return strona_ekranu(
        request,
        kon,
        "ksiegi/obroty_salda.html",
        {"kolumny": KOLUMNY, "wiersze": wiersze, "okres": okres, "liczba_kont": liczba_kont, "zgadza_sie": zgadza_sie},
    )
