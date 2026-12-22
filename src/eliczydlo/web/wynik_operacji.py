"""Wspólne drobiazgi tras (faktury, KSeF, dokumenty, kontrahenci).

Moduł nie zawiera logiki księgowej: składa odpowiedź z wyniku operacji
lokalnej (`operacje.jednorazowo`) i zamienia napisy z formularza na liczby
całkowite albo odmowę 400. Trasy POST wołają adapter (`klienci.polecenia`)
albo kolejkę same (reguła 14), więc tu ich nie ma.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import Response

from eliczydlo.web.formaty import tekst
from eliczydlo.web.operacje import StanOperacji, nowy_token
from eliczydlo.web.strony import SZABLONY

_MIESIAC = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


def liczba_calkowita(napis: str, pole: str) -> int:
    """Identyfikator z formularza (`"12"` → 12) albo 400 z nazwą pola."""
    napis = napis.strip()
    if not napis.isascii() or not napis.isdigit():
        raise HTTPException(status_code=400, detail=f"Pole „{pole}” musi być liczbą całkowitą.")
    return int(napis)


def data_iso(napis: str, pole: str) -> str:
    """Data `RRRR-MM-DD` z pola formularza albo 400 z nazwą pola. Odmowa u
    źródła stoi w usłudze (`ustaw_date`); strona sprawdza zapis wcześniej,
    żeby zły napis nie kosztował rezerwacji tokenu operacji."""
    napis = napis.strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", napis):
            raise ValueError
        return date.fromisoformat(napis).isoformat()
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"Pole „{pole}”: {napis!r} nie jest datą w zapisie RRRR-MM-DD."
        ) from None


def tak_nie(napis: str, pole: str) -> bool:
    """Wybór „tak” albo „nie” z formularza, bez wartości domyślnej, albo 400 z nazwą pola. Pusty
    wybór to odmowa, nie „nie”: program nie zakłada za człowieka ani TP, ani usługi budowlanej."""
    wartosc = napis.strip()
    if wartosc not in ("tak", "nie"):
        raise HTTPException(status_code=400, detail=f"Pole „{pole}” ma wartość tak albo nie.")
    return wartosc == "tak"


def okres_z_napisu(napis: str | None, domyslny: str) -> str:
    """Miesiąc `RRRR-MM` z zapytania albo pola; brak = `domyslny`. Zły zapis
    to 400, nie zgadywanie."""
    if napis is None or not napis.strip():
        return domyslny
    napis = napis.strip()
    if not _MIESIAC.fullmatch(napis):
        raise HTTPException(status_code=400, detail=f"Zły miesiąc: {napis!r} (oczekiwano RRRR-MM).")
    return napis


def odpowiedz_operacji(
    request: Request,
    tytul: str,
    wynik: dict[str, Any],
    stan: StanOperacji,
    *,
    klucz_tekstu: str = "wynik",
    odswiez_widok: bool = False,
    odnow_token: str = "",
    szablon: str = "_wynik.html",
    kontekst: dict[str, Any] | None = None,
) -> Response:
    """Fragment `_wynik.html` z wyniku `operacje.jednorazowo`: odmowa
    operacji (`blad`) to 400, operacja z formularza jeszcze trwająca 409.
    `odswiez_widok` (domyślnie wyłączone) przeładowuje widok przez `HX-Refresh` po udanym wykonaniu; trasa
    włącza go tylko wtedy, gdy wynik jest samym potwierdzeniem. Bez przeładowania formularz dostaje nowy token
    przez `odnow_token`, a ze starym tokenem wracałby wynik pierwszego wykonania. `odnow_token` (id ukrytego pola `token_operacji`
    w formularzu) dostaje po każdej odpowiedzi, poza trwającą operacją, nowy token przez `hx-swap-oob`,
    więc także bez przeładowania (odmowa, powtórka) kolejny zapis z innymi danymi jest nowym zapisem.
    `szablon` i `kontekst` pozwalają dołożyć do fragmentu bloki podmieniane poza celem (`hx-swap-oob`), tak jak token."""
    blad = "blad" in wynik
    if stan == "w_toku":
        status = 409
    else:
        status = 400 if blad else 200
    odpowiedz = SZABLONY.TemplateResponse(
        request,
        szablon,
        {
            "tytul": tytul,
            "tekst": tekst(wynik["blad"] if blad else wynik.get(klucz_tekstu, "")),
            "blad": blad,
            "powtorka": stan == "powtorka",
            "odnow": {"id": odnow_token, "token": nowy_token()} if odnow_token and stan != "w_toku" else None,
            **(kontekst or {}),
        },
        status_code=status,
    )
    if odswiez_widok and not blad and stan == "wykonano":
        odpowiedz.headers["HX-Refresh"] = "true"
    return odpowiedz
