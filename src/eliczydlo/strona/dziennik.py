"""Dziennik strony: bilet, klucz i token z adresu nie trafiają do żadnego logu programu.

Adresy z biletem (`/start?bilet=`), linkami rejestracji i resetu 2FA (`/logowanie/link/`) idą w ścieżce żądania,
więc zapis dostępu uvicorna by je wypisał. Dlatego dostęp jest wyłączony, a każdy rekord przechodzi jeszcze przez
maskowanie, bo `uvicorn.access` potrafi wrócić do aktywnego stanu po kolejnym `dictConfig`, a wyjątek z trasy
może nieść adres w treści. Lokalny start idzie przez `serwer_uvicorn`, a fabryka pod `uvicorn --factory` przez
`utworz_serwerowa`. Oba zakładają to samo przez `zabezpiecz_dziennik`, więc zasady są w jednym miejscu.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

import uvicorn
from starlette.types import ASGIApp

# Kształt tokenów: `token_urlsafe`, czyli litery, cyfry, `_` i `-`. Wartość po prefiksie znika, prefiks zostaje.
_SEKRET = re.compile(r"(bilet=|/logowanie/link/|csrf=|X-Klucz-Okna:\s*)[A-Za-z0-9_\-]+", re.IGNORECASE)
_MARKER = "_eliczydlo_dziennik_zabezpieczony"


def zamaskuj(tekst: str) -> str:
    return _SEKRET.sub(lambda dopasowanie: dopasowanie.group(1) + "***", tekst)


def serwer_uvicorn(app: ASGIApp) -> uvicorn.Server:
    """Serwer lokalnej strony. Zabezpieczenia dziennika zakłada `zabezpiecz_dziennik`."""
    zabezpiecz_dziennik()
    return uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))


def zabezpiecz_dziennik() -> None:
    """Wyłącza dziennik dostępu uvicorna i zakłada maskowanie na fabrykę rekordów, więc obejmuje każdy logger, także `uvicorn.*`.

    Powtórne wywołanie nic nie zmienia.
    """
    # `access_log=False` działa tylko do następnego `dictConfig`, więc logger jest wyłączony wprost
    logging.getLogger("uvicorn.access").disabled = True
    fabryka = logging.getLogRecordFactory()
    if getattr(fabryka, _MARKER, False):
        return

    def zabezpieczona(*args: object, **kwargs: object) -> logging.LogRecord:
        rekord = fabryka(*args, **kwargs)
        _zamaskuj_rekord(rekord)
        return rekord

    setattr(zabezpieczona, _MARKER, True)
    factory: Callable[..., logging.LogRecord] = zabezpieczona
    logging.setLogRecordFactory(factory)


def _zamaskuj_rekord(rekord: logging.LogRecord) -> None:
    # Kształt `args` zostaje bez zmian, bo formatery (np. dostępu uvicorna) czytają z niego konkretne pola.
    # Maskuje się napis formatu, napisy w `args` i słownik `args`, a wyjątek idzie jako cały tekst.
    if isinstance(rekord.msg, str):
        rekord.msg = zamaskuj(rekord.msg)
    else:
        rekord.msg = zamaskuj(str(rekord.msg))
    args: object = rekord.args
    if isinstance(args, dict):
        rekord.args = {klucz: _zamaskuj_wartosc(wartosc) for klucz, wartosc in args.items()}
    elif isinstance(args, tuple) and args:
        rekord.args = tuple(_zamaskuj_wartosc(wartosc) for wartosc in args)
    if rekord.exc_info is not None:
        slad = logging.Formatter().formatException(rekord.exc_info)
        rekord.exc_text = zamaskuj(slad)


def _zamaskuj_wartosc(wartosc: object) -> object:
    if isinstance(wartosc, str):
        return zamaskuj(wartosc)
    if wartosc is None or isinstance(wartosc, int | float):
        return wartosc
    # Adres bywa obiektem (np. `httpx.URL`), a jego tekst powstaje dopiero przy zapisie, więc sprawdza się go tutaj.
    # Obiekt bez sekretu zostaje sobą, bo formatery czytają jego typ.
    tekst = str(wartosc)
    zamaskowany = zamaskuj(tekst)
    return wartosc if zamaskowany == tekst else zamaskowany
