"""Fabryka aplikacji strony.

Unit `eliczydlo-web.service` uruchamia:

    uvicorn --factory eliczydlo.web.aplikacja:utworz_aplikacje --uds /run/eliczydlo-sock/web.sock

czyli woła `utworz_aplikacje` BEZ argumentów: config z
`ELICZYDLO_CONFIG`, rejestr z `ELICZYDLO_REJESTR`, klucze `totp_klucz` i
`sesja_klucz` z `$CREDENTIALS_DIRECTORY` (`UstawieniaWeb.z_srodowiska`).
Brak czegokolwiek to odmowa startu z komunikatem (reguła 5). Testy podają
`UstawieniaWeb` wprost.

Start sprawdza od razu `web.db` i bazę księgową (otwarcie przez
`klienci.sesja.otworz_baze`), żeby brak migracji albo pliku bazy było
widać w `journalctl` przy starcie, a nie przy pierwszym logowaniu.

Każda trasa poza `/logowanie…`, `/static/…`, `/czcionki/…` i `/zdrowie` jest chroniona
zależnościami całej aplikacji. Strona wysyła też
sama CSP bez `unsafe-inline` (Caddy dokłada swoje nagłówki).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

import eliczydlo.faktury
from eliczydlo.bledy import BazaError, KonfiguracjaError
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import ekrany
from eliczydlo.web.limity import LimitTresci
from eliczydlo.web.strony import KATALOG_STATYKOW, SZABLONY, przekieruj
from eliczydlo.web.trasy import logowanie, sesja, zadania
from eliczydlo.web.ustawienia import UstawieniaWeb
from eliczydlo.web.zaleznosci import (

    WymaganeLogowanie,
    baza_kont,
    baza_podmiotu,
    straz_csrf,
    straz_sesji,
)

#: Polityka treści: wszystko z własnego pochodzenia, bez skryptów i stylów
#: inline (htmx z pliku lokalnego, `includeIndicatorStyles:false`,
#: `allowEval:false`), bez osadzania strony w ramkach.
CSP = (
    "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'"
)

NAGLOWKI_BEZPIECZENSTWA = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}

#: Odmowa dla zapisu (POST) z wygasłą sesją. `ui.js` pokazuje ją pod formularzem, więc zdanie mówi, że nic nie zapisano.
SESJA_WYGASLA_ZAPIS = (
    "Sesja wygasła. Nic nie zapisano. Zaloguj się w nowej karcie, skopiuj wpisane dane, odśwież tę stronę "
    "i wyślij formularz."
)
#: Odmowa dla odpytania stanu zadania (GET). Nic tu nie zapisuje się samo, więc zdanie kieruje do sprawdzenia zadania.
SESJA_WYGASLA_ODPYTANIE = "Sesja wygasła. Zaloguj się w nowej karcie i sprawdź stan zadania, zanim zlecisz je ponownie."


def utworz_aplikacje(ustawienia: UstawieniaWeb | None = None) -> FastAPI:
    """Fabryka dla uvicorn: ustawienia (z środowiska, gdy brak argumentu),
    sprawdzenia startowe baz, potem `zloz_aplikacje`."""
    ust = ustawienia if ustawienia is not None else UstawieniaWeb.z_srodowiska()
    sesja_bazy.migracja_przy_starcie(ust.cfg)
    with baza_kont(ust):
        pass
    with baza_podmiotu(ust, ust.cfg.firma_nip):
        pass
    return zloz_aplikacje(ust)


def zloz_aplikacje(ust: UstawieniaWeb) -> FastAPI:
    """Trasy, straże, nagłówki i pliki statyczne — bez dotykania baz (test
     składa z tego listę tras już przy zbieraniu testów)."""
    app = FastAPI(
        title="Księgowość kowalski.example",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(straz_sesji), Depends(straz_csrf)],
    )
    app.state.ustawienia = ust
    # Ekrany znajduje rejestr (`web/trasy/<klucz>.py` z `EKRAN` i `router`):
    # dopisanie ekranu nie wymaga zmiany tego pliku.
    rejestr = ekrany.zaladuj()
    app.state.rejestr = rejestr

    async def wymagane_logowanie(request: Request, _blad: Exception) -> Response:
        # Żądanie htmx dostaje 401 z powodem, a nie przekierowanie: htmx wstawiłby wtedy w miejsce wyniku całą stronę
        # logowania. Straż sesji działa przed trasą, więc nic nie zostało zapisane.
        if request.headers.get("HX-Request") == "true":
            tresc = SESJA_WYGASLA_ODPYTANIE if request.method == "GET" else SESJA_WYGASLA_ZAPIS
            return JSONResponse(status_code=401, content={"detail": tresc})
        # Ciasteczka nie kasujemy: sesja w trakcie logowania (po haśle albo
        # po linku rejestracji) ma przetrwać zajrzenie na stronę chronioną.
        # Nieważna sesja i tak nie istnieje już po stronie serwera.
        return przekieruj("/logowanie")

    async def baza_niedostepna(request: Request, blad: Exception) -> Response:
        return SZABLONY.TemplateResponse(
            request, "blad.html", {"blad": str(blad)}, status_code=503
        )

    app.add_exception_handler(WymaganeLogowanie, wymagane_logowanie)
    for wyjatek in (
        BazaError,
        KonfiguracjaError,
    ):
        app.add_exception_handler(wyjatek, baza_niedostepna)

    # Limit treści żądania: dodany PRZED middleware nagłówków, więc
    # odpowiedź 413 też dostaje nagłówki bezpieczeństwa.
    app.add_middleware(
        LimitTresci, domyslny=ekrany.LIMIT_FORMULARZA, limity_plikow=ekrany.limity_wgrywania(rejestr)
    )

    @app.middleware("http")
    async def naglowki(
        request: Request, dalej: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        odpowiedz = await dalej(request)
        for nazwa, wartosc in NAGLOWKI_BEZPIECZENSTWA.items():
            odpowiedz.headers[nazwa] = wartosc
        if not request.url.path.startswith(("/static/", "/czcionki/")):
            odpowiedz.headers["Cache-Control"] = "no-store"
        return odpowiedz

    app.mount("/static", StaticFiles(directory=KATALOG_STATYKOW), name="static")
    app.mount(
        "/czcionki",
        StaticFiles(directory=Path(eliczydlo.faktury.__file__).parent / "czcionki"),
        name="czcionki",
    )
    app.include_router(logowanie.router)
    app.include_router(zadania.router)
    app.include_router(sesja.router)
    for wpis in rejestr:
        app.include_router(wpis.router)

    @app.get("/zdrowie")
    def zdrowie() -> Response:
        return PlainTextResponse("ok")

    return app
