"""Port wydań: jedno zapytanie do GitHub Releases o najnowsze wydanie programu.

Połączenie powstaje tylko wtedy, gdy ktoś zleca sprawdzenie wersji. Awaria sieci i odpowiedź bez czytelnego
numeru albo adresu wydania to odmowa, a nie zgadnięty wynik.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from eliczydlo import __version__
from eliczydlo.moduly.rdzen.usluga_wersja import odmowa_nieczytelna, odmowa_nieznana
from eliczydlo.silnik.porty import Wydanie

REPOZYTORIUM = "maciejdrazkowski/eliczydlo"
_URL_NAJNOWSZE = f"https://api.github.com/repos/{REPOZYTORIUM}/releases/latest"
# Krótki limit: sprawdzenie nie może zatrzymać programu na dłużej niż chwilę.
_LIMIT_S = 10.0
# GitHub odrzuca zapytanie bez User-Agent, a Accept przypina wersję API, której kształt odpowiedzi czytamy.
_NAGLOWKI = {"Accept": "application/vnd.github+json", "User-Agent": f"eliczydlo/{__version__}"}


@dataclass(frozen=True, slots=True)
class PortWydanGitHub:
    # Transport podmienia się tylko w testach, żeby nie łączyć się z siecią.
    transport: httpx.BaseTransport | None = None

    def najnowsze(self) -> Wydanie:
        try:
            with httpx.Client(transport=self.transport, timeout=_LIMIT_S) as klient:
                odpowiedz = klient.get(_URL_NAJNOWSZE, headers=_NAGLOWKI)
                odpowiedz.raise_for_status()
                dane: object = odpowiedz.json()
        except (httpx.HTTPError, ValueError) as blad:
            raise odmowa_nieznana() from blad
        if not isinstance(dane, dict):
            raise odmowa_nieczytelna()
        numer = dane.get("tag_name")
        adres = dane.get("html_url")
        if not isinstance(numer, str) or not isinstance(adres, str):
            raise odmowa_nieczytelna()
        return Wydanie(numer=numer, adres=adres)
