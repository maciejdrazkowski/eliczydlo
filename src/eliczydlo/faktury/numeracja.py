"""Numeracja ciągła faktur sprzedaży: `FV/{rok}/{nr_w_roku}`, bez dziur,
odporna na przerwanie w połowie wystawiania (zadanie —
"numer nie może się zmarnować ani powtórzyć").

Mechanizm (patrz komentarz w migracji `0004_faktury_sprzedazy.sql`):

1. `zarezerwuj_numer` liczy kolejny numer i ZAPISUJE wiersz
   `faktura_sprzedazy` (status='robocza') w JEDNEJ transakcji SQLite
   (`BEGIN IMMEDIATE` — blokuje innych pisarzy na czas obliczenia i
   zapisu, więc dwa równoległe wywołania nie mogą policzyć tego samego
   "następnego" numeru). Przerwanie PRZED commitem: SQLite nic nie
   zapisał, numer nie został zużyty — kolejna próba liczy ten sam numer.
   Przerwanie PO commicie: wiersz istnieje trwale, numer jest
   przydzielony na zawsze temu szkicowi.

2. Dopóki istnieje NIEDOKOŃCZONY szkic (`status='robocza'`) dla danego
   roku, `zarezerwuj_numer` ODMAWIA założyć nowy — zwraca ten sam
   szkic do wznowienia. To jest twardy wymóg: nowy numer nigdy nie
   "przeskakuje" nad niedokończonym, bo to właśnie stworzyłoby dziurę
   (numer zmarnowany) albo, przy nieuwadze, podwójne przydzielenie.

3. Serie są dwie i każda ma WŁASNĄ przestrzeń numerów w roku (migracja
   0041, `UNIQUE (seria, rok, nr_w_roku)`): `FV` — faktury podstawowe,
   `FK` — faktury korygujące (
   seria `FK/{rok}/{nr}`). Obie gwarancje wyżej obowiązują w obrębie
   serii: szkic FK nie blokuje numeru FV i odwrotnie, bo nie zajmują
   wspólnych numerów.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja

Seria = Literal["FV", "FK"]


class NiedokonczonaFakturaError(RuntimeError):
    """Istnieje niedokończony szkic faktury (status='robocza') dla tego
    roku — musi zostać dokończony, zanim powstanie nowy numer. Zapobiega
    marnowaniu i duplikowaniu numerów.

    Wznowienie NIE jest osobną operacją: `faktury.wystaw.wystaw` samo
    podejmuje istniejący szkic (`niedokonczony_szkic` przed rezerwacją),
    a treść faktury buduje od nowa — można więc zmienić dane i wystawić
    ją inaczej niż za pierwszym razem. Program celowo nie ma sposobu
    PORZUCENIA szkicu: numer jest przypisany trwale i porzucenie go
    zrobiłoby dziurę w numeracji."""


@dataclass(frozen=True)
class SzkicFaktury:
    id: int
    numer: str
    rok: int
    nr_w_roku: int


def _szkic_z_wiersza(wiersz: sqlite3.Row) -> SzkicFaktury:
    return SzkicFaktury(
        id=wiersz["id"], numer=wiersz["numer"], rok=wiersz["rok"], nr_w_roku=wiersz["nr_w_roku"]
    )


def niedokonczony_szkic(
    conn: sqlite3.Connection, rok: int, seria: Seria = "FV"
) -> SzkicFaktury | None:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id, numer, rok, nr_w_roku FROM faktura_sprzedazy "
        "WHERE rok = ? AND seria = ? AND status = 'robocza' ORDER BY nr_w_roku LIMIT 1",
        (rok, seria),
    ).fetchone()
    return _szkic_z_wiersza(wiersz) if wiersz else None


def zarezerwuj_numer(
    conn: sqlite3.Connection,
    rok: int,
    seria: Seria = "FV",
    *,
    koryguje_fakture_id: int | None = None,
    typ_korekty: int | None = None,
) -> SzkicFaktury:
    """Zwraca szkic z nowo przydzielonym numerem — albo, jeśli istnieje
    już niedokończony szkic tego roku, podnosi `NiedokonczonaFakturaError`
    zamiast go pominąć.

    Sprawdzenie duplikatu, obliczenie numeru, zapis wiersza i wpis do
    dziennika są w JEDNEJ transakcji. Do sprawdzenie duplikatu
    leżało przed `BEGIN IMMEDIATE`, a wpis do dziennika po commicie —
    dwóch równoległych pisarzy mogło więc przejść sprawdzenie jednocześnie,
    a przerwanie między commitem a dziennikiem zostawiało przydzielony
    numer bez śladu audytowego.

    Szkic serii `FK` rezerwuje się dla KONKRETNEJ korekty:
    `koryguje_fakture_id` i `typ_korekty` są wymagane (CHECK z migracji
    0041 spina je z serią). Przy wznowieniu szkicu `faktury.wystaw.wystaw`
    nadpisuje oba razem z resztą treści — dokładnie tak, jak szkic FV może
    zostać wystawiony z innymi danymi niż za pierwszym razem.
    """
    if (seria == "FK") != (koryguje_fakture_id is not None and typ_korekty is not None):
        raise ValueError(
            "Szkic serii FK wymaga wskazania faktury korygowanej i typu korekty; "
            "szkic serii FV nie może ich mieć."
        )
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = niedokonczony_szkic(conn, rok, seria)
        if istniejacy is not None:
            raise NiedokonczonaFakturaError(
                f"Niedokończony szkic {istniejacy.numer} (id={istniejacy.id}) już istnieje "
                f"dla roku {rok} — numer jest mu przypisany trwale.\n"
                "CO ZROBIĆ: dokończ go. Uruchom wystawianie faktury ponownie — "
                "program sam podejmie ten szkic i zbuduje treść faktury od nowa, "
                "więc dane mogą być inne niż za pierwszym razem. W oknie robi to "
                "kreator faktury, który pokazuje baner wznowienia.\n"
                "Nowy numer powstanie dopiero po dokończeniu tego szkicu — "
                "przeskoczenie nad nim zrobiłoby dziurę w numeracji."
            )

        wiersz = conn.execute(
            "SELECT COALESCE(MAX(nr_w_roku), 0) AS maks FROM faktura_sprzedazy "
            "WHERE rok = ? AND seria = ?",
            (rok, seria),
        ).fetchone()
        nastepny = wiersz["maks"] + 1
        numer = f"{seria}/{rok}/{nastepny}"
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, status, seria, koryguje_fakture_id, typ_korekty
            )
            VALUES (?, ?, ?, 'robocza', ?, ?, ?)
            """,
            (numer, rok, nastepny, seria, koryguje_fakture_id, typ_korekty),
        )

        from eliczydlo.core.db import wymagany_lastrowid

        szkic = SzkicFaktury(
            id=wymagany_lastrowid(cur), numer=numer, rok=rok, nr_w_roku=nastepny
        )
        dziennik.zapisz(
            conn,
            operacja="rezerwacja_numeru_faktury",
            encja="faktura_sprzedazy",
            dane_po={"id": szkic.id, "numer": szkic.numer},
        )
    return szkic
