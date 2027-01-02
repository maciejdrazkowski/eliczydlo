"""Fabryka aplikacji strony: trasy, straże, nagłówek CSP, limit treści i pliki statyczne.

Każda odpowiedź ma CSP, także 404, 413 i 500, bo nagłówek dokłada zewnętrzny middleware.
Wyjątek programu nie trafia do przeglądarki: zapisuje się w logu, a strona pokazuje „Błąd programu”.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from eliczydlo.operacje.srodowisko import srodowisko_programu
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.strona.dziennik import zabezpiecz_dziennik
from eliczydlo.strona import stany
from eliczydlo.strona.ekrany import EKRANY, Ekran
from eliczydlo.strona.firmy import PrzekierowanieFirmy, podlacz_firmy, straz_firmy
from eliczydlo.strona.logowanie.trasy import podlacz_logowanie, przedluz_sesje
from eliczydlo.strona.logowanie.ustawienia import czytaj_sekcje_strona
from eliczydlo.strona.menu import sprawdz_ekrany
from eliczydlo.strona.nowe_ksiegi import podlacz_nowe_ksiegi
from eliczydlo.strona.nowe_ksiegi_przelaczenie import podlacz_przelaczenie
from eliczydlo.strona.odmowy import status_odmowy, strona_odmowy
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.pliki import podlacz_pliki
from eliczydlo.strona.straze import WymaganeLogowanie, straz_csrf, straz_hosta, straz_origin, straz_sesji, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.wiecej import podlacz_wiecej

if TYPE_CHECKING:
    from eliczydlo.operacje.srodowisko import Srodowisko

_log = logging.getLogger(__name__)

CSP = "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"

#: Limit treści każdego żądania. Formularz z polami tekstowymi nie potrzebuje więcej niż 1 MiB.
LIMIT_ZADANIA = 1024 * 1024

KATALOG_STATYCZNY = Path(__file__).parent / "statyczne"


class _ZadanieZaDuze(Exception):
    pass


def _opis_za_duze() -> OpisOdmowy:
    return OpisOdmowy(
        kod="strona.zadanie_za_duze",
        komunikat="Wysłane dane są za duże. Nic nie zapisano.",
        co_dalej="Zmniejsz dane i wyślij ponownie.",
        pole=None,
        przepisy=(),
    )


async def _zadanie_za_duze(scope: Scope, receive: Receive, send: Send) -> None:
    await strona_odmowy(Request(scope, receive), _opis_za_duze(), 413)(scope, receive, send)


async def _blad_http(request: Request, wyjatek: Exception) -> Response:
    # FastAPI zamienia wyjątek czytania treści trasy na 400 i zostawia go jako przyczynę, więc limit poznaje się po niej.
    if isinstance(wyjatek.__cause__, _ZadanieZaDuze):
        return strona_odmowy(request, _opis_za_duze(), 413)
    assert isinstance(wyjatek, HTTPException)
    return await http_exception_handler(request, wyjatek)


class OgraniczTresc:
    """Odrzuca treść ponad `LIMIT_ZADANIA`: po `Content-Length` od razu, bez niego w czasie czytania."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        deklarowana = dict(scope.get("headers", [])).get(b"content-length", b"")
        if deklarowana.isdigit() and int(deklarowana) > LIMIT_ZADANIA:
            await _zadanie_za_duze(scope, receive, send)
            return

        odebrano = 0

        async def licz() -> Message:
            nonlocal odebrano
            wiadomosc = await receive()
            if wiadomosc["type"] == "http.request":
                odebrano += len(wiadomosc.get("body", b""))
                if odebrano > LIMIT_ZADANIA:
                    raise _ZadanieZaDuze()
            return wiadomosc

        zaczeto = False

        async def wysylaj(wiadomosc: Message) -> None:
            nonlocal zaczeto
            if wiadomosc["type"] == "http.response.start":
                zaczeto = True
            await send(wiadomosc)

        try:
            await self.app(scope, licz, wysylaj)
        except _ZadanieZaDuze:
            # Po wysłaniu nagłówków odpowiedzi nie da się już zamienić na 413
            if zaczeto:
                raise
            await _zadanie_za_duze(scope, receive, send)


class NaglowkiIBledy:
    """Dokłada CSP do każdej odpowiedzi i zamienia nieobsłużony wyjątek na „Błąd programu”."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        zaczeto = False

        async def wysylaj(wiadomosc: Message) -> None:
            nonlocal zaczeto
            if wiadomosc["type"] == "http.response.start":
                zaczeto = True
                naglowki: list[tuple[bytes, bytes]] = [(b"content-security-policy", CSP.encode("ascii"))]
                # Dane firmy zmieniają się między wejściami, więc odpowiedź poza plikami statycznymi nie trafia do pamięci podręcznej
                if not scope["path"].startswith("/statyczne/"):
                    naglowki.append((b"cache-control", b"no-store"))
                wiadomosc["headers"] = [*wiadomosc.get("headers", []), *naglowki]
            await send(wiadomosc)

        try:
            await self.app(scope, receive, wysylaj)
        except Exception:
            _log.exception("Błąd w trasie strony")
            if zaczeto:
                raise
            opis = OpisOdmowy(
                kod="blad.programu",
                komunikat="Błąd programu.",
                co_dalej="Otwórz program ponownie. Jeśli błąd wraca, zgłoś go.",
                pole=None,
                przepisy=(),
            )
            await strona_odmowy(Request(scope, receive), opis, 500)(scope, receive, wysylaj)


class IkonaStrony:
    """Ikona karty pod /favicon.ico, ta sama co w <link rel=icon>.

    Przeglądarka pyta o nią sama, bez sesji, więc obsługa stoi przed zależnościami trasy (straż sesji).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == "/favicon.ico" and scope["method"] in ("GET", "HEAD"):
            await FileResponse(KATALOG_STATYCZNY / "favicon.svg", media_type="image/svg+xml")(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _odmowa(request: Request, wyjatek: Exception) -> Response:
    assert isinstance(wyjatek, Odmowa)
    opis = wyjatek.opis()
    return strona_odmowy(request, opis, status_odmowy(opis))


def _brak_sesji(_request: Request, _wyjatek: Exception) -> Response:
    return RedirectResponse("/logowanie", status_code=303)


def _przekierowanie_firmy(_request: Request, wyjatek: Exception) -> Response:
    assert isinstance(wyjatek, PrzekierowanieFirmy)
    return RedirectResponse(wyjatek.adres, status_code=303)


def utworz(ust: UstawieniaStrony, sr: Srodowisko, *, ekrany: tuple[Ekran, ...] = EKRANY) -> FastAPI:
    """Aplikacja strony. `sr` zapisuje w stanie aplikacji dla tras operacji.

    `ekrany` domyślnie są programowe; rejestr bez modułów, które je zasilają, podaje `ekrany=()`.
    """
    app = FastAPI(
        title="eLiczydło",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[
            Depends(straz_hosta),
            Depends(straz_origin),
            Depends(straz_sesji),
            Depends(straz_csrf),
            Depends(straz_firmy),
        ],
    )
    app.state.ustawienia = ust
    app.state.srodowisko = sr
    # Rejestr i ekrany czytają trasy, rama i menu z tego miejsca, więc nie ma drugiego źródła
    app.state.rejestr = sr.rejestr
    app.state.ekrany = ekrany
    # Ekran niezgodny z rejestrem wykrywa się przy starcie, a nie przy pierwszym wejściu na ekran
    uwagi = sprawdz_ekrany(sr.rejestr, ekrany)
    if uwagi:
        raise ValueError(" ".join(uwagi))
    # Lokalna strona trzyma sesje w słowniku; serwer podmienia magazyn na bazę kont w `podlacz_logowanie`
    app.state.sesje = {}
    # Nowa wersja sprawdza się raz przy starcie, a ramy czytają wynik z aplikacji, bez sieci przy każdej stronie.
    # Kopia tylko do odczytu tego nie robi, bo sprawdzenie zapisuje wiersz wykonania i zmieniałby plik kopii.
    app.state.aktualizacja = None if ust.tryb is Tryb.KOPIA else stany.sprawdz_przy_starcie(sr, ust.config)
    app.add_exception_handler(Odmowa, _odmowa)
    app.add_exception_handler(HTTPException, _blad_http)
    app.add_exception_handler(WymaganeLogowanie, _brak_sesji)
    app.add_exception_handler(PrzekierowanieFirmy, _przekierowanie_firmy)
    # Middleware dodany ostatni jest zewnętrzny: CSP dostaje też odpowiedź 413 z OgraniczTresc
    app.add_middleware(IkonaStrony)
    app.add_middleware(OgraniczTresc)
    app.add_middleware(NaglowkiIBledy)
    app.mount("/statyczne", StaticFiles(directory=KATALOG_STATYCZNY), name="statyczne")

    @app.get("/zdrowie")
    def zdrowie() -> PlainTextResponse:
        return PlainTextResponse("ok")

    @app.get("/")
    def glowna(request: Request) -> RedirectResponse:
        # Dom firmy to pierwszy ekran rejestru. Bez firmy w sesji albo bez ekranów wraca do listy firm.
        if not ekrany or not tozsamosc(request).firma_id:
            return RedirectResponse("/firmy", status_code=303)
        return RedirectResponse(ekrany[0].adres, status_code=303)

    podlacz_firmy(app)
    podlacz_nowe_ksiegi(app)
    podlacz_wiecej(app)
    podlacz_pliki(app)
    # Przedłużenie sesji ma jedną trasę we wszystkich trybach; straże sprawdzają sesję i CSRF przed nią
    app.add_api_route("/sesja/aktywna", przedluz_sesje, methods=["POST"], name="sesja-aktywna")
    podlacz_logowanie(app)
    return app


def utworz_serwerowa() -> FastAPI:
    """Fabryka dla uvicorn. Rejestr podaje `ELICZYDLO_REJESTR`, adres `[strona] origin` z configu `ELICZYDLO_CONFIG`."""
    # `uvicorn --factory` nie woła `serwer_uvicorn`, więc zabezpieczenia dziennika zakłada sama fabryka
    zabezpiecz_dziennik()
    sr = srodowisko_programu()
    config = Path(_zmienna_srodowiska("ELICZYDLO_CONFIG"))
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=Path(_zmienna_srodowiska("ELICZYDLO_REJESTR")),
        # Logowanie czyta sekcję [strona] i klucze z tego configu, więc bez niego fabryka nie wystartuje
        config=config,
        origin=czytaj_sekcje_strona(config).origin,
        stan=None,
        zegar=sr.zegar,
    )
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    # Aktualizacja bazy działa też na serwerze, więc jej trasa idzie z przełączenia, a zamykania procesu tu nie ma
    podlacz_przelaczenie(app, ust, _serwer_nie_zamyka)
    return app


def _serwer_nie_zamyka(kod: int) -> None:
    # Serwer nie ma okna, które zamknęłoby proces. Ekran przełączenia działa tylko na stronie lokalnej, więc tu nie wołamy.
    raise ValueError(f"Serwer nie zamyka procesu, a dostał zamknięcie z kodem {kod}.")


def _zmienna_srodowiska(nazwa: str) -> str:
    wartosc = os.environ.get(nazwa, "")
    if not wartosc:
        raise ValueError(f"Brak zmiennej {nazwa}: strona serwerowa nie wie, skąd wziąć ustawienia.")
    return wartosc
