"""Dziennik zdarzeń: append-only log audytowy każdej mutacji.

Zasada audytu: żadnych UPDATE/DELETE na
zaksięgowanych danych — korekty przez zapisy stornujące, wszystko
przechodzi przez `zapisz`.

## Dwa rodzaje śladu

Dziennik odpowiada na dwa różne pytania i każde wymaga innego momentu
zapisu:

- **co się stało** — `zapisz`. Wpis jest częścią tej samej transakcji
  co opisywana zmiana, więc dzieli jej los: skutek bez wpisu ani wpis bez
  skutku nie są możliwe.
- **czego spróbowano i nie wyszło** — `zapisz_probe`. Wpis MUSI przeżyć
  wycofanie, bo opisuje właśnie to wycofanie. Idzie więc przez
  `core.transakcja.po_wycofaniu` i wykonuje się po `rollback`, kiedy
  blokada pisarza jest już zwolniona.

Do `zapisz` commitował sam. Miało to dwa skutki: wpis
audytowy przeżywał awarię operacji, którą opisywał (ślad mówił o
zdarzeniu, do którego nie doszło), a przy okazji `commit` kasował
savepointy SQLite i uniemożliwiał wycofanie bloku zagnieżdżonego.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import biezacy
from eliczydlo.bledy import nazwa_bledu
from eliczydlo.core.transakcja import po_wycofaniu, transakcja


def _wpisz(
    conn: sqlite3.Connection,
    operacja: str,
    encja: str,
    dane_przed: dict[str, Any] | None,
    dane_po: dict[str, Any] | None,
    encja_id: int | None = None,
) -> int:
    # Koperta kontekstu jest brana ze zmiennej kontekstowej, nie z
    # argumentu: przekazywanie jej przez kilkanaście warstw wywołań, z
    # których żadna jej nie potrzebuje, kończy się tym, że gdzieś ktoś
    # jej nie przekaże. Brak koperty NIE jest błędem — odczyty i kod
    # spoza warstwy usług jej nie mają i mieć nie muszą.
    kontekst = biezacy()
    cur = conn.execute(
        """
        INSERT INTO dziennik_zdarzen
            (operacja, encja, encja_id, dane_przed, dane_po,
             command_id, source, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            operacja,
            encja,
            encja_id,
            json.dumps(dane_przed, ensure_ascii=False) if dane_przed is not None else None,
            json.dumps(dane_po, ensure_ascii=False) if dane_po is not None else None,
            kontekst.command_id if kontekst else None,
            kontekst.source if kontekst else None,
            kontekst.reason if kontekst else None,
        ),
    )
    # `cursor.lastrowid` jest typowane `int | None`. Do tej pory `None`
    # był tu tłumiony `# type: ignore`, czyli przemycany pod deklaracją
    # `-> int` — a `zapisz` zwraca ten identyfikator dalej, do
    # wiązania wpisu dziennika z innymi tabelami. `None` wyszedłby
    # dopiero jako `TypeError` w środku transakcji, daleko od miejsca,
    # w którym powstał. `wymagany_lastrowid` podnosi błąd tutaj i mówi,
    # co się stało.
    return wymagany_lastrowid(cur)


def zapisz(
    conn: sqlite3.Connection,
    operacja: str,
    encja: str,
    dane_przed: dict[str, Any] | None = None,
    dane_po: dict[str, Any] | None = None,
    encja_id: int | None = None,
) -> int:
    """Dopisuje wpis do dziennik_zdarzen. Zwraca id wpisu.

    Nie commituje — wpis jest częścią otaczającej transakcji i wycofuje
    się razem z opisywaną zmianą. Tak ma być: ślad o zdarzeniu, do
    którego nie doszło, jest gorszy niż brak śladu. Do odnotowania
    nieudanej próby służy `zapisz_probe`.

    `encja_id` wskazuje OBIEKT, którego zdarzenie dotyczy, i jest
    opcjonalne, bo są zdarzenia bez pojedynczego obiektu (zrzut kopii
    zapasowej, eksport, zamknięcie okresu). Podane, pozwala wyciągnąć
    historię jednego środka trwałego czy jednej faktury przez
    `wpisy_encji`; pominięte, wpis zostaje widoczny wyłącznie w
    `wpisy`.
    """
    return _wpisz(conn, operacja, encja, dane_przed, dane_po, encja_id)


def zapisz_probe(
    conn: sqlite3.Connection,
    operacja: str,
    encja: str,
    dane_przed: dict[str, Any] | None = None,
    encja_id: int | None = None,
) -> None:
    """Odnotowuje próbę, która ma zostać w dzienniku także wtedy, gdy
    operacja się nie powiedzie.

    Wpis powstaje DOPIERO przy wycofaniu — jeżeli operacja się uda, nie
    ma go wcale, bo wtedy `zapisz` opisuje już rzeczywisty skutek.
    Operacja trafia do dziennika z sufiksem `.nieudana`, a powód
    niepowodzenia ląduje w `dane_po`.

    Wołane poza transakcją nie robi nic — nie ma czego wycofywać.

    UWAGA dla wołającego: w chwili wykonania baza jest w stanie SPRZED
    operacji. `dane_przed` muszą więc być zebrane wcześniej i przekazane
    tutaj przez wartość, a nie odczytane w środku.
    """

    def slad(awaria: BaseException) -> None:
        # Własna, samodzielna transakcja: ten wpis wykonuje się już PO
        # wycofaniu operacji, czyli poza nią. Bez `transakcja` byłby
        # jedynym zapisem w programie idącym w autocommit — wyjątkiem
        # od inwariantu „każdy zapis wewnątrz transakcji", którego
        # pilnuje `test_inwariant_mutacje_w_transakcji.py`.
        with transakcja(conn):
            _wpisz(
                conn,
                f"{operacja}.nieudana",
                encja,
                dane_przed,
                {"blad": nazwa_bledu(awaria), "komunikat": str(awaria)},
                encja_id,
            )

    po_wycofaniu(conn, slad)


def wpisy(conn: sqlite3.Connection, encja: str | None = None) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    if encja is None:
        return conn.execute(
            "SELECT * FROM dziennik_zdarzen ORDER BY id"
        ).fetchall()
    return conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE encja = ? ORDER BY id", (encja,)
    ).fetchall()


def wpisy_encji(
    conn: sqlite3.Connection, *, encja: str, encja_id: int
) -> list[sqlite3.Row]:
    """Historia zmian JEDNEGO obiektu — od najstarszej do najnowszej.

    `wpisy(conn, encja)` filtruje po NAZWIE encji, czyli po nazwie
    tabeli, i na pytanie „co się działo z tym konkretnym środkiem
    trwałym" odpowiada historią wszystkich środków naraz. Ta funkcja
    zawęża do obiektu, bo tego wymaga karta składnika (ekran 19) i
    historia profilu podatkowego (ekran 21).

    Wpisy bez `encja_id` (zdarzenia bez pojedynczego obiektu: zrzut
    kopii, eksport, zamknięcie okresu) do wyniku NIE wchodzą — filtr
    idzie po równości, a `NULL = ?` nie jest w SQL prawdą. Tak ma być:
    „nie wiadomo, którego obiektu dotyczy" nie jest tym samym co
    „dotyczy tego".

    Historia sięga wstecz tylko tam, gdzie `encja_id` był zapisany.
    Migracja 0026 uzupełniła go wstecz wyłącznie dla
    `encja = 'srodek_trwaly'` — dla pozostałych encji wpisy sprzed tej
    migracji mają NULL i widać je jedynie przez `wpisy`.
    """
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM dziennik_zdarzen "
        "WHERE encja = ? AND encja_id = ? ORDER BY id",
        (encja, encja_id),
    ).fetchall()
