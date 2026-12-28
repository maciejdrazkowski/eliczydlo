"""Jednorazowe tokeny operacji.

Każdy formularz mutujący niesie token wygenerowany przy renderowaniu
strony. Wyjątek: formularz z `data-nowy-token` (wydruk bez odświeżania strony) dostaje nowy token po wysłaniu w `ui.js`.
Operacja lokalna rezerwuje go w `web.db` (`konta.magazyn`): drugi
POST z tym samym tokenem dostaje wynik pierwszego zamiast drugiego
skutku. Klucz rezerwacji niesie też skrót danych formularza
(`zaleznosci.straz_csrf`), więc ten sam formularz z innymi danymi to
nowy zapis, a nie powtórka wyniku poprzedniego. Operacja sieciowa
przekazuje token do `uslugi.kolejka.zlec`, gdzie `UNIQUE(token_operacji)`
daje to samo bez `web.db`.
"""

from __future__ import annotations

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

StanOperacji = Literal["wykonano", "powtorka", "w_toku"]

#: Odmowa, gdy z tego samego tokenu wysłano już inne dane, a poprzednia próba trwa albo skończyła się niepewnie.
BLOKADA_ZMIENIONYCH_DANYCH = (
    "Z tego formularza wysłano już tę operację z innymi danymi, a jej skutek nie jest pewny: trwa, "
    "przerwała się albo odmówiono ją bez potwierdzenia, że nic nie zostało zapisane. "
    "Odśwież stronę i sprawdź skutek, zanim wyślesz zmienione dane."
)


def nowy_token() -> str:
    return secrets.token_urlsafe(24)


def sprawdz_token(token: str) -> str:
    if not _TOKEN.fullmatch(token):
        raise HTTPException(status_code=400, detail="Brak albo zły token operacji.")
    return token


def jednorazowo(
    ust: UstawieniaWeb,
    operacja: str,
    token: str,
    wykonaj: Callable[[], dict[str, Any]],
    *,
    skrot_danych: str,
    odmowa_zwalnia_token: bool = False,
    ustawia_stan: bool = False,
) -> tuple[dict[str, Any], StanOperacji]:
    """Wykonuje operację lokalną najwyżej raz na token.

    Klucz w `web.db` to `operacja:token`, a przy niepustym `skrot_danych` (skrót pól formularza z
    `zaleznosci.straz_csrf`) `operacja:token:skrot`. Ten sam formularz z tymi samymi danymi dostaje wynik
    pierwszego wysłania. Inne dane z tym samym tokenem to nowy zapis, chyba że poprzednia próba z tego tokenu
    trwa albo skończyła się niepewnie: wtedy operacja się nie wykonuje, a odpowiedź każe odświeżyć stronę
    (stan `w_toku`, 409). Odmowa operacji (wyjątek) też jest wynikiem i powtórka dostaje tę samą odmowę.
    `skrot_danych` nie ma wartości domyślnej, żeby każda trasa podała go świadomie: trasa lokalna
    `request.state.skrot_danych`, a trasa ze skutkiem na zewnątrz albo nieodwracalnym pusty napis.
    Treść odmowy pokazuje tylko wyjątek domenowy (`ODMOWY_DOMENOWE`); inny wyjątek to „Błąd programu”,
    a jego ślad trafia do logu.

    `odmowa_zwalnia_token` (tylko trasa, której serwis jest atomowy i idempotentny domenowo, np. zatwierdzenie
    propozycji banku): odmowa domeny zwalnia token zamiast go zamykać, bo nic nie zostało zapisane i poprawione
    wysłanie ma się wykonać. Odmowa `BazaError` (może oznaczać częściowy zapis) i błąd programu zostają jako
    wynik z `niepewny`, więc inne dane z tym tokenem czekają na odświeżenie strony.

    `ustawia_stan` (operacja, której zapis ustawia stan, np. prawo do odliczenia): nowszy zapis z innymi danymi
    zastępuje wynik poprzedniego zapisu z tego tokenu, zamiast go powtarzać (`magazyn.zarezerwuj_token`, `zastepuje`).
    Ponowne wysłanie starego formularza po nowszym zapisie ustawi stan jeszcze raz, tak jak kliknął człowiek."""
    rodzina = f"{operacja}:{sprawdz_token(token)}"
    klucz = f"{rodzina}:{skrot_danych}" if skrot_danych else rodzina
    with baza_kont(ust) as web:
        stan = magazyn.zarezerwuj_token(web, klucz, rodzina, zastepuje=ustawia_stan)
    if stan.stan == "zakonczony":
        assert stan.wynik is not None
        return stan.wynik, "powtorka"
    if stan.stan == "w_toku":
        return (
            {
                "blad": "Ta operacja z tego formularza jeszcze trwa albo przerwała się. "
                "Odśwież stronę i sprawdź jej skutek, zanim spróbujesz ponownie."
            },
            "w_toku",
        )
    if stan.stan == "zablokowany":
        return {"blad": BLOKADA_ZMIENIONYCH_DANYCH}, "w_toku"
    try:
        wynik = wykonaj()
    except ODMOWY_DOMENOWE as blad:  # odmowa domeny też jest wynikiem tokenu
        wynik = {"blad": opis_odmowy(blad)}
        if odmowa_zwalnia_token and not isinstance(blad, BazaError):
            with baza_kont(ust) as web:
                magazyn.zwolnij_token(web, klucz)
            return wynik, "wykonano"
        wynik["niepewny"] = True
    except Exception:  # noqa: BLE001 — błąd programu też zamyka token, ale bez treści wyjątku na ekranie
        log.exception("Operacja %s: błąd programu", operacja)
        wynik = {"blad": BLAD_PROGRAMU, "niepewny": True}
    with baza_kont(ust) as web:
        magazyn.zakoncz_token(web, klucz, wynik)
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
