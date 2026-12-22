"""Jednorazowe tokeny operacji.

Każdy formularz mutujący niesie token wygenerowany przy renderowaniu
strony. Wyjątek: formularz z `data-nowy-token` (wydruk bez odświeżania strony) dostaje nowy token po wysłaniu w `ui.js`.
Operacja lokalna rezerwuje go w `web.db` (`konta.magazyn`): drugi
POST z tym samym tokenem dostaje wynik pierwszego zamiast drugiego
skutku. Operacja sieciowa przekazuje token do `uslugi.kolejka.zlec`,
gdzie `UNIQUE(token_operacji)` daje to samo bez `web.db`.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from collections.abc import Callable
from typing import Any, Literal

from fastapi import HTTPException

from eliczydlo.bledy import BazaError
from eliczydlo.konta import magazyn
from eliczydlo.web.formaty import BLAD_PROGRAMU, ODMOWY_DOMENOWE, opis_odmowy
from eliczydlo.web.ustawienia import UstawieniaWeb
from eliczydlo.web.zaleznosci import baza_kont

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,64}")

# Klucz w zapisanym wyniku, pod którym leży odcisk danych formularza (nie trafia do odpowiedzi).
_ODCISK = "_odcisk"
POWTORKA_INNE_DANE = (
    "Ta operacja z tego formularza już została wykonana z innymi danymi. "
    "Odśwież stronę, żeby wpisać nowe dane."
)

StanOperacji = Literal["wykonano", "powtorka", "w_toku"]


def nowy_token() -> str:
    return secrets.token_urlsafe(24)


def sprawdz_token(token: str) -> str:
    if not _TOKEN.fullmatch(token):
        raise HTTPException(status_code=400, detail="Brak albo zły token operacji.")
    return token


def odcisk_formularza(*pola: str) -> str:
    """Odcisk danych formularza dla `jednorazowo(odcisk=…)`: te same pola to ten sam odcisk."""
    return json.dumps(pola, ensure_ascii=False)


def jednorazowo(
    ust: UstawieniaWeb,
    operacja: str,
    token: str,
    wykonaj: Callable[[], dict[str, Any]],
    *,
    odmowa_zwalnia_token: bool = False,
    odcisk: str = "",
) -> tuple[dict[str, Any], StanOperacji]:
    """Wykonuje operację lokalną najwyżej raz na token.

    Klucz w `web.db` to `operacja:token`, więc token jednej operacji nie
    zwróci wyniku innej. Odmowa operacji (wyjątek) też jest wynikiem i
    powtórka dostaje tę samą odmowę. Treść odmowy pokazuje tylko wyjątek
    domenowy (`ODMOWY_DOMENOWE`); inny wyjątek to „Błąd programu”, a jego
    ślad trafia do logu.

    `odcisk` (`odcisk_formularza` z pól formularza): powtórka tym samym tokenem
    z INNYMI danymi nie dostaje wyniku pierwszego zapisu, tylko odmowę, żeby
    druga rata albo poprawka nie wyglądała na zapisaną. Po udanym zapisie strona
    się przeładowuje (`odswiez_sam`), więc nowe dane idą z nowym tokenem.

    `odmowa_zwalnia_token` (tylko trasa, której serwis jest atomowy i idempotentny
    domenowo, np. zatwierdzenie propozycji banku): odmowa domeny zwalnia token zamiast
    go zamyka, bo nic nie zostało zapisane i poprawione wysłanie ma wykonać się.
    Odmowa `BazaError` (może oznaczać częściowy zapis) i błąd programu zawsze
    zamykają token."""
    klucz = f"{operacja}:{sprawdz_token(token)}"
    with baza_kont(ust) as web:
        stan = magazyn.zarezerwuj_token(web, klucz)
    if stan.stan == "zakonczony":
        assert stan.wynik is not None
        zapisany = dict(stan.wynik)
        if zapisany.pop(_ODCISK, "") != odcisk:
            # Nie jest to powtórka tego samego wysłania, więc stan `wykonano` (bez dopisku „wynik wcześniejszego wysłania”).
            return {"blad": POWTORKA_INNE_DANE}, "wykonano"
        return zapisany, "powtorka"
    if stan.stan == "w_toku":
        return (
            {
                "blad": "Ta operacja z tego formularza jeszcze trwa albo przerwała się. "
                "Odśwież stronę i sprawdź jej skutek, zanim spróbujesz ponownie."
            },
            "w_toku",
        )
    try:
        wynik = wykonaj()
    except ODMOWY_DOMENOWE as blad:  # odmowa domeny też jest wynikiem tokenu
        wynik = {"blad": opis_odmowy(blad)}
        if odmowa_zwalnia_token and not isinstance(blad, BazaError):
            with baza_kont(ust) as web:
                magazyn.zwolnij_token(web, klucz)
            return wynik, "wykonano"
    except Exception:  # noqa: BLE001 — błąd programu też zamyka token, ale bez treści wyjątku na ekranie
        log.exception("Operacja %s: błąd programu", klucz.partition(":")[0])
        wynik = {"blad": BLAD_PROGRAMU}
    with baza_kont(ust) as web:
        magazyn.zakoncz_token(web, klucz, {**wynik, _ODCISK: odcisk} if odcisk else wynik)
    return wynik, "wykonano"


def wykonaj_bez_tokenu(operacja: str, wykonaj: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Operacja, której ponowne wywołanie ma dać nowy skutek (wydruk z bieżącego stanu), bez tokenu.
    Odmowa domeny to `blad` z jej treścią, inny wyjątek to "Błąd programu" z śladem w logu, jak w `jednorazowo`."""
    try:
        return wykonaj()
    except ODMOWY_DOMENOWE as blad:
        return {"blad": opis_odmowy(blad)}
    except Exception:  # noqa: BLE001 — błąd programu nie ma treści na ekranie, ślad idzie do logu
        log.exception("Operacja %s: błąd programu", operacja)
        return {"blad": BLAD_PROGRAMU}
