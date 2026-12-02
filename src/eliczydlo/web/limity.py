"""Limit rozmiaru treści żądania po stronie aplikacji.

Czysty middleware ASGI: żądanie z `Content-Length` ponad limit trasy
dostaje 413 od razu, a bez nagłówka (kodowanie porcjowane) treść jest
liczona w czasie czytania i przerywana po przekroczeniu limitu. Dzięki
temu wgrany plik nie jest czytany do końca przez straż CSRF
(`request.form`) tylko po to, by trasa go potem odrzuciła.

Limit trasy: `LIMIT_FORMULARZA` (1 MiB) albo, dla tras wgrywających,
zadeklarowany limit pliku (`Ekran.limity_wgrywania`) plus narzut
multipart.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: Narzut formularza multipart (granice, nagłówki, pola tekstowe) ponad
#: sam plik.
NARZUT_MULTIPART = 64 * 1024


class _TrescZaDuza(Exception):
    pass


class LimitTresci:
    def __init__(self, app: ASGIApp, *, domyslny: int, limity_plikow: Mapping[str, int]) -> None:
        self.app = app
        self.domyslny = domyslny
        self.limity: dict[str, int] = {s: l + NARZUT_MULTIPART for s, l in limity_plikow.items()}

    def limit_dla(self, sciezka: str) -> int:
        return self.limity.get(sciezka, self.domyslny)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limit_dla(scope["path"])
        naglowki: MutableMapping[bytes, bytes] = dict(scope.get("headers", []))
        deklarowana = naglowki.get(b"content-length", b"")
        odpowiedz = PlainTextResponse("Treść żądania za duża.", status_code=413)
        if deklarowana.isdigit() and int(deklarowana) > limit:
            await odpowiedz(scope, receive, send)
            return

        odebrano = 0

        async def licz() -> Message:
            nonlocal odebrano
            wiadomosc = await receive()
            if wiadomosc["type"] == "http.request":
                odebrano += len(wiadomosc.get("body", b""))
                if odebrano > limit:
                    raise _TrescZaDuza
            return wiadomosc

        zaczeto = False

        async def wysylaj(wiadomosc: Message) -> None:
            nonlocal zaczeto
            if wiadomosc["type"] == "http.response.start":
                zaczeto = True
            await send(wiadomosc)

        try:
            await self.app(scope, licz, wysylaj)
        except _TrescZaDuza:
            if zaczeto:
                raise
            await odpowiedz(scope, receive, send)

