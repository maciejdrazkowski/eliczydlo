"""Plan zmiany: podgląd i zatwierdzenie tej samej usługi, z jednym kodem planu.

`proba` liczy zapis w bloku, który się wycofuje, i zwraca wynik bez śladu po próbie. `zatwierdz` liczy plan od nowa
w transakcji i zapisuje go tylko wtedy, gdy jego kod zgadza się z kodem z podglądu. Dzięki temu odmowa jednej pozycji
nie zostawia zapisu pliku, a podgląd nie może pokazać czegoś, czego zatwierdzenie nie zapisze.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import bez_sladow, transakcja
from eliczydlo.uslugi.wejscie import operacja

T = TypeVar("T")


@dataclass(frozen=True)
class PlanZmiany:
    operacja: str
    dane: dict[str, object]
    skutek: object
    kod: str


class _KoniecProby(Exception):
    """Wyprowadza blok podglądu poza `with`, żeby się wycofał. Wynik trzyma wołający, nie wyjątek."""


def kod_planu(dane: dict[str, object]) -> str:
    """Pierwsze 12 znaków sha256 z kanonicznego JSON planu: dwa podglądy tego samego stanu dają ten sam kod."""
    kanoniczny = json.dumps(dane, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(kanoniczny.encode("utf-8")).hexdigest()[:12]


def proba(conn: sqlite3.Connection, wykonaj: Callable[[], T]) -> T:
    """Liczy `wykonaj` w bloku, który się wycofuje, i zwraca jego wynik.

    Zapisy do bazy znikają razem z blokiem, a ślady po próbach z `po_wycofaniu` nie zostają. Pliki zapisane w próbie
    też znikają: ich sprzątanie idzie osobną kolejką (`sprzataj_po_wycofaniu`), której `bez_sladow` nie ucina. Wyjątek z `wykonaj`
    leci dalej bez zmian: podgląd, który padł, nie daje wyniku.
    """
    wynik: list[T] = []
    try:
        with transakcja(conn), bez_sladow(conn):
            wynik.append(wykonaj())
            raise _KoniecProby()
    except _KoniecProby:
        return wynik[0]


def zatwierdz(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kod: str,
    policz: Callable[[], PlanZmiany],
    wykonaj: Callable[[PlanZmiany], T],
) -> T:
    """Zapisuje plan z podglądu w jednej transakcji.

    Plan liczy się od nowa w tej samej transakcji. Gdy jego kod nie zgadza się z podanym, odmawia bez zapisu: stan
    zmienił się od podglądu i człowiek musi zobaczyć nowy plan, zanim go zatwierdzi.
    """
    with operacja(conn, kontekst), transakcja(conn):
        plan = policz()
        if plan.kod != kod:
            raise NieprawidloweDaneError(
                "Stan zmienił się od podglądu, więc nic nie zapisano. "
                "Pokaż podgląd jeszcze raz i zatwierdź nową wersję.",
                kod="plan.zmienil_sie",
            )
        return wykonaj(plan)
