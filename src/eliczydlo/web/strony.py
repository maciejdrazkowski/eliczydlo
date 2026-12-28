"""Szablony, pliki statyczne i ciasteczka strony.

Szablony nie liczą (reguła 16): dostają gotowe napisy z trasy albo z
adaptera. Ciasteczka strony mają zawsze `Secure; HttpOnly;
SameSite=Strict; Path=/` i nazwy z przedrostkiem `__Host-` (bez `Domain`).
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from eliczydlo.web.adres_okresu import okres_w
from eliczydlo.web.auth import sesje
from eliczydlo.web.ustawienia import UstawieniaWeb

KATALOG_SZABLONOW = Path(__file__).parent / "szablony"
KATALOG_STATYKOW = Path(__file__).parent / "static"



@lru_cache(maxsize=None)
def _skrot_pliku(sciezka: Path) -> str:
    return hashlib.sha256(sciezka.read_bytes()).hexdigest()[:10]


def statyka(sciezka: str, *, katalog: Path = KATALOG_STATYKOW) -> str:
    """Adres pliku statycznego z `?v=<10 znaków sha256 treści>`: zmiana pliku
    zmienia adres, więc przeglądarka nie trzyma starego arkusza. Skrót liczony
    raz na plik (cache procesu; po edycji pliku trzeba restartu usługi, tak
    samo jak dla szablonów). Fragment (`#ikona` w `<use href>`) dopisuje
    szablon PO wywołaniu, czyli po zapytaniu."""
    return f"/static/{sciezka}?v={_skrot_pliku(katalog / sciezka)}"


SZABLONY = Jinja2Templates(directory=str(KATALOG_SZABLONOW))
SZABLONY.env.globals["statyka"] = statyka
SZABLONY.env.globals["okres_w"] = okres_w


def ustaw_ciastko(odpowiedz: Response, nazwa: str, wartosc: str, *, max_age: int | None) -> None:
    odpowiedz.set_cookie(
        nazwa,
        wartosc,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def usun_ciastko(odpowiedz: Response, nazwa: str) -> None:
    odpowiedz.delete_cookie(nazwa, path="/", secure=True, httponly=True, samesite="strict")


def przekieruj(adres: str) -> RedirectResponse:
    return RedirectResponse(adres, status_code=303)


def csrf_logowania(request: Request, ust: UstawieniaWeb) -> str:
    """Token CSRF stron logowania: ten z ciasteczka, gdy podpis się zgadza,
    inaczej nowy."""
    obecny = request.cookies.get(sesje.CIASTKO_CSRF, "")
    if obecny and sesje.csrf_logowania_poprawny(ust.klucz_sesji, obecny):
        return obecny
    return sesje.csrf_logowania(ust.klucz_sesji)


def strona_logowania(
    request: Request,
    ust: UstawieniaWeb,
    szablon: str,
    kontekst: dict[str, Any],
    *,
    status: int = 200,
) -> Response:
    """Strona spod `/logowanie…` z tokenem CSRF (formularz + ciasteczko)."""
    csrf = csrf_logowania(request, ust)
    odpowiedz = SZABLONY.TemplateResponse(
        request, szablon, {"csrf": csrf, **kontekst}, status_code=status
    )
    ustaw_ciastko(odpowiedz, sesje.CIASTKO_CSRF, csrf, max_age=None)
    return odpowiedz


def strona(
    request: Request, szablon: str, kontekst: dict[str, Any], *, csrf: str, status: int = 200
) -> Response:
    """Strona dla zalogowanej sesji: `csrf` sesji trafia do formularzy i do
    `hx-headers` (HTMX wysyła go w nagłówku `X-CSRF-Token`)."""
    return SZABLONY.TemplateResponse(
        request, szablon, {"csrf": csrf, "zalogowany": True, **kontekst}, status_code=status
    )
