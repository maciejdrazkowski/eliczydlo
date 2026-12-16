"""Sprawozdanie finansowe (księgi handlowe) — odpowiednik
`gui/screens/sprawozdanie.py`.

Odczyt: `polecenia.pobierz_sprawozdanie` (bilans i RZiS ostatniego okresu
obrotowego; kwoty jako gotowe napisy). Wydruk: POST →
`polecenia.eksportuj_sprawozdanie`, który liczy sprawozdanie OD NOWA,
zapisuje plik w `20_BIEZACE/{rok}/sprawozdanie/` i wpis w dzienniku
zdarzeń; odpowiedzią jest pobranie tego pliku (token operacji: powtórka
oddaje ten sam plik, nie generuje drugiego). To NIE jest e-Sprawozdanie
w strukturze MF — takiego pliku program nie wytwarza. Tor: księgi
handlowe (KPiR: 404).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import KsiegiError
from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import plik_po_operacji
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="sprawozdanie", sciezka="/sprawozdanie")

KOLUMNY = (
    Kolumna("pozycja", "Pozycja"),
    Kolumna("tytul", "Tytuł"),
    Kolumna("kwota", "Kwota", liczba=True),
    Kolumna("kwota_poprzedni", "Rok poprzedni", liczba=True),
)


def _wiersze(zrodlo: tuple[polecenia.WierszSprawozdania, ...]) -> list[dict[str, str]]:
    return [
        {"pozycja": w.pozycja, "tytul": w.tytul, "kwota": w.kwota, "kwota_poprzedni": w.kwota_poprzedni}
        for w in zrodlo
    ]


@router.get(EKRAN.sciezka)
def sprawozdanie(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_sprawozdanie(kon.cfg, kon.conn, kontekst=kon.kontekst("sprawozdanie finansowe"))
        widok = {
            "okres": f"{dane.okres_nazwa} (na dzień {dane.na_dzien})" if dane.okres_nazwa else "",
            "polityka": f"Załącznik nr {dane.zalacznik}, rachunek zysków i strat: wariant {dane.wariant_rzis}",
            "aktywa": _wiersze(dane.aktywa),
            "pasywa": _wiersze(dane.pasywa),
            "rzis": _wiersze(dane.rzis),
            "wynik": f"Wynik netto: {dane.wynik_netto} (z sald kont wynikowych: {dane.wynik_z_sald})",
            "sumy": f"Suma aktywów: {dane.suma_aktywow}. Suma pasywów: {dane.suma_pasywow}.",
            "zgadza_sie": dane.zgadza_sie,
        }
    return strona_ekranu(
        request,
        kon,
        "sprawozdanie/sprawozdanie.html",
        {
            "kolumny": KOLUMNY,
            "token_eksportu": operacje.nowy_token(),
            "token_dokumentacji": operacje.nowy_token(),
            **widok,
        },
    )


@router.post(f"{EKRAN.sciezka}/eksport")
def eksport(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        return polecenia.eksportuj_sprawozdanie(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wydruk sprawozdania finansowego")
        )

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="sprawozdanie_eksport",
        tytul="Wydruk sprawozdania",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/dokumentacja-polityki")
def dokumentacja_polityki(request: Request, token_operacji: str = Form("")) -> Response:
    """Dokumentacja polityki na dzień wyświetlanego sprawozdania, ten sam dzień co
    okno (`na_dzien` z `pobierz_sprawozdanie`)."""

    def wykonaj(kon: KontekstEkranu) -> Path:
        dane = polecenia.pobierz_sprawozdanie(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: dokumentacja polityki")
        )
        if not dane.okres_nazwa:
            raise KsiegiError(
                "Brak okresu obrotowego, więc nie ma dnia, na który opisać politykę.",
                kod="ksiegi.okres_brak",
            )
        return polecenia.wydruk_dokumentacji_polityki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dokumentacja polityki"),
            na_dzien=date.fromisoformat(dane.na_dzien),
        )

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="dokumentacja_polityki",
        tytul="Dokumentacja polityki",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )
