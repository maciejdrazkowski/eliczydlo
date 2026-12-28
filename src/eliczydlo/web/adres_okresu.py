"""Miesiąc nagłówka w adresach wewnętrznych: jedna funkcja dla Pythona i dla szablonów.

Odsyłacz, formularz (`action`, `hx-post`), odświeżenie fragmentu i przekierowanie po zapisie
dopisują `okres` tym samym `dopisz_okres`, więc każdy adres prowadzi do tego samego miesiąca.
Adres, który już niesie `okres`, zostaje bez zmian. Pliki statyczne i wylogowanie nie dostają miesiąca."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jinja2 import pass_context

_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_BEZ_MIESIACA = ("/static/", "/wyloguj")


def dopisz_okres(adres: str, okres: str) -> str:
    """Adres z `okres=RRRR-MM` w zapytaniu. Pusty `okres` albo adres spoza ścieżek wewnętrznych zostaje bez zmian."""
    if not okres:
        return adres
    if not _MIESIAC.fullmatch(okres):
        raise ValueError(f"zły miesiąc w adresie: {okres!r}")
    if not adres.startswith("/") or adres.startswith("//"):
        return adres
    czesci = urlsplit(adres)
    if czesci.path.startswith(_BEZ_MIESIACA[0]) or czesci.path == _BEZ_MIESIACA[1]:
        return adres
    zapytanie = parse_qsl(czesci.query, keep_blank_values=True)
    # Adres, który już niesie miesiąc (`okres` albo `miesiac` ekranu), nie dostaje drugiego: jeden adres, jeden miesiąc.
    if any(klucz in ("okres", "miesiac") for klucz, _ in zapytanie):
        return adres
    zapytanie.append(("okres", okres))
    return urlunsplit(("", "", czesci.path, urlencode(zapytanie), czesci.fragment))


@pass_context
def okres_w(kontekst: Any, adres: str) -> str:
    """Wariant dla szablonów: miesiąc bierze z `okres_naglowka` kontekstu strony."""
    return dopisz_okres(adres, str(kontekst.get("okres_naglowka") or ""))
