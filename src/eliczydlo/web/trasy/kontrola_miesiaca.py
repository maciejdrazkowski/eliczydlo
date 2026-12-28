"""Ekran „Rozliczenie miesiąca — Kontrola” (krok 3 z 7) na stronie.

Odpowiednik `gui/screens/kontrola_miesiaca.py`: lista problemów kroku 3
z `pobierz_stan_rozliczenia_miesiaca` i jedna mutacja —
`oznacz_kontrole_zakonczona` (ślad w dzienniku zdarzeń). Przycisk jest
włączony dokładnie wtedy, gdy krok 3 nie ma problemów (ten sam warunek,
który sprawdza usługa i odmawia `RozliczenieError`); strona nie
dokłada własnego warunku.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    kroki_jako_wiersze,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_z_napisu,
    problemy_jako_wiersze,
)

router = APIRouter()
EKRAN = Ekran(klucz="kontrola_miesiaca", sciezka="/kontrola")

_KROK = 3


@router.get(EKRAN.sciezka)
def kontrola(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz, kon.cfg)
        stan, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(
                kon.cfg, kon.conn, okres, kontekst=kon.kontekst("kontrola miesiąca")
            )
        )
        kontekst: dict[str, object] = {
            "okres": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "odmowa": odmowa,
            "stan": None,
            "token": operacje.nowy_token(),
        }
        if stan is not None:
            problemy = stan.kroki[_KROK - 1].problemy
            odsylacze = Odsylacze(request, kon.cfg, kon.conn, okres, EKRAN.klucz)
            kontekst.update(
                stan={
                    "kroki": kroki_jako_wiersze(stan, odsylacze),
                    "problemy": problemy_jako_wiersze(problemy, odsylacze),
                    "poza_zakresem": stan.poza_zakresem_ksiegi,
                    "mozna_zakonczyc": not problemy,
                    "liczba_problemow": str(len(problemy)),
                }
            )
    return strona_ekranu(request, kon, "kontrola_miesiaca/kontrola.html", kontekst)


@router.post("/kontrola/zakoncz")
def zakoncz_kontrole(
    request: Request, okres: str = Form(""), token_operacji: str = Form("")
) -> Response:
    okres = okres_z_napisu(okres or None, "")
    if not okres:
        return odpowiedz_wyniku(request, "Kontrola miesiąca", {"blad": "Brak okresu."}, "wykonano")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.oznacz_kontrole_zakonczona(
                kon.cfg,
                kon.conn,
                okres,
                kontekst=kon.kontekst(f"strona: kontrola miesiąca {okres} zakończona"),
            )
            return {"tekst": f"Kontrola miesiąca {okres} oznaczona jako zakończona (wpis w dzienniku zdarzeń)."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, f"kontrola:{okres}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Kontrola miesiąca", wynik, stan)
