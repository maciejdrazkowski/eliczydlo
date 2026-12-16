"""Dziennik księgowań (księgi handlowe) — odpowiednik
`gui/screens/ksiegi_dziennik.py`.

Odczyt: `polecenia.pobierz_dziennik` — dziennik ostatniego okresu obrotowego.
Pusty `okres_nazwa` znaczy „nie ma żadnego okresu obrotowego” (normalny stan
świeżej spółki, nie awaria). Dwie akcje wołają te same polecenia co CLI i okno:
wskazanie osoby odpowiedzialnej za zapisy oraz wydruk dziennika. Tor: księgi
handlowe (KPiR: 404).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import plik_po_operacji, uruchom
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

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
    return strona_ekranu(
        request,
        kon,
        "ksiegi/dziennik.html",
        {"kolumny": KOLUMNY, "wiersze": wiersze, "okres": okres, "token": operacje.nowy_token()},
    )


@router.post(f"{EKRAN.sciezka}/osoba")
def osoba(request: Request, token_operacji: str = Form(""), nazwa: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.ustal_osobe_odpowiedzialna(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: osoba odpowiedzialna za zapisy"), nazwa=nazwa
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_osoba_ustal",
        tytul="Osoba odpowiedzialna",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/wydruk")
def wydruk(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        return polecenia.wydruk_dziennika(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wydruk dziennika")
        )

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="dziennik_wydruk",
        tytul="Wydruk dziennika",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )
