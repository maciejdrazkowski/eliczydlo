"""Zadania kolejki: zlecenie operacji sieciowej i stan dla HTMX.

Strona nie ma sieci: operację sieciową tylko zleca
(`uslugi.kolejka.zlec`, token operacji z formularza — przez
`UNIQUE(token_operacji)`), a wykonuje ją worker. Fragment stanu odpytuje
sam siebie co 2 s (`hx-trigger="every 2s"`), dopóki zadanie nie dojdzie
do stanu końcowego (`kolejka.stan`).

Szkielet zleca jedno zadanie: sprawdzenie kontrahenta na białej liście
(`kontrahent_sprawdz`) — to nim sprawdza się drogę strona → kolejka →
worker → proxy na serwerze.
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.podsumowania_zadan import podsumuj
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.zaleznosci import baza_podmiotu, sesja_zalogowana, ustawienia

router = APIRouter()

#: Id ukrytego pola `token_operacji` formularza, który zleca zadanie (np. `tok-pull`). Stan zadania
#: przyjmuje go w zapytaniu, więc tylko ten kształt trafia do odpowiedzi.
_ID_TOKENU_FORMULARZA = re.compile(r"tok-[a-z-]{1,40}")


def widok_zadania(zadanie: kolejka.Zadanie | None, *, odnow_token: str = "") -> dict[str, Any] | None:
    """Dane fragmentu `_zadanie.html` dla zadania kolejki; `None`, gdy zadania nie ma. Ekran, który
    wstawia fragment w swojej stronie, bierze to samo co `fragment_zadania`. `odnow_token` opisuje
    `fragment_zadania`."""
    if zadanie is None:
        return None
    return {
        "token": zadanie.token_operacji,
        "rodzaj": zadanie.rodzaj,
        "stan": zadanie.stan,
        "zakonczone": zadanie.zakonczone,
        "zlecono": zadanie.zlecono_ts,
        "wynik": "" if zadanie.wynik is None else json.dumps(zadanie.wynik, ensure_ascii=False, indent=2),
        "podsumowanie": podsumuj(zadanie.rodzaj, zadanie.wynik),
        "blad_zadania": (zadanie.wynik or {}).get("blad", "") if zadanie.stan == "blad" else "",
        "odpytuj": f"?odnow={odnow_token}" if odnow_token and not zadanie.zakonczone else "",
        "odnow": {"id": odnow_token, "token": operacje.nowy_token()}
        if odnow_token and zadanie.stan == "zakonczone"
        else None,
    }


def fragment_zadania(
    request: Request,
    zadanie: kolejka.Zadanie | None,
    *,
    blad: str = "",
    status: int = 200,
    nowy_token: tuple[str, str] | None = None,
    odnow_token: str = "",
) -> Response:
    """Fragment HTMX stanu zadania kolejki (`_zadanie.html`): odpytuje sam
    siebie co 2 s do stanu końcowego (`kolejka.stan`). Wspólny dla wszystkich ekranów — trasa
    ekranu zleca `kolejka.zlec` i zwraca ten fragment; stan odpytuje
    `GET /zadania/{token}` (dowolny rodzaj zadania).

    `nowy_token` (id pola, token) podmienia w formularzu pole tokenu operacji po zleceniu.
    Bez tego po przyjęciu zadania ten sam token daje odmowę konfliktu przy poprawionych danych.

    `odnow_token` (id pola `token_operacji` formularza) dostaje nowy token przez `hx-swap-oob`
    dopiero, gdy zadanie `zakonczone`: kolejne zlecenie jest wtedy nowym zadaniem. W toku formularz
    trzyma token, więc ponowny klik trafia w to samo zadanie. Po `blad` token zostaje: kolejka każe
    sprawdzić listę i odświeżyć stronę, zanim ponowi się operację."""
    widok = widok_zadania(zadanie, odnow_token=odnow_token)
    return SZABLONY.TemplateResponse(
        request,
        "_zadanie.html",
        {"z": widok, "blad": blad, "nowy_token": nowy_token},
        status_code=status,
    )


@router.post("/zadania/biala-lista")
def zlec_biala_liste(
    request: Request,
    token_operacji: str = Form(""),
    nip: str = Form(""),
    na_dzien: str = Form(""),
) -> Response:
    ust = ustawienia(request)
    s = sesja_zalogowana(request)
    token = operacje.sprawdz_token(token_operacji)
    with baza_podmiotu(ust, s.entity_id) as (_cfg, conn):
        try:
            zadanie = kolejka.zlec(
                conn,
                token,
                "kontrahent_sprawdz",
                {"nip": nip.strip(), "na_dzien": na_dzien.strip()},
                kontekst=sesja_bazy.nowy_kontekst(
                    s.entity_id, zrodlo="web", powod="strona: biała lista kontrahenta"
                ),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)


@router.get("/zadania/{token}")
def stan_zadania(request: Request, token: str, odnow: str = Query("")) -> Response:
    ust = ustawienia(request)
    s = sesja_zalogowana(request)
    with baza_podmiotu(ust, s.entity_id) as (_cfg, conn):
        zadanie = kolejka.stan(conn, operacje.sprawdz_token(token))
    if zadanie is None:
        return fragment_zadania(request, None, blad="Nie ma takiego zadania.", status=404)
    odnow_token = odnow if _ID_TOKENU_FORMULARZA.fullmatch(odnow) else ""
    return fragment_zadania(request, zadanie, odnow_token=odnow_token)
