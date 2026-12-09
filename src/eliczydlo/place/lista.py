"""Listy płac: zapis i odczyt wierszy (migracja 0074).

Zapis wywołuje wyłącznie `uslugi.place`, w jednej transakcji z dziennikiem
zdarzeń; kwoty przychodzą policzone z `place.obliczenia` i trafiają do bazy
bez ponownego liczenia, więc wiersze i wydruk są zawsze takie same. Odczyty
zwracają kwoty jako `Decimal` (baza trzyma je jako tekst dziesiętny) —
formowanie napisów zostaje warstwie wydruku i klientom.

Odczyty czytają wiersze po pozycji (bez zmiany `conn.row_factory`), bo część
wołających czyta to samo połączenie jako krotki.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.core.db import wymagany_lastrowid

STATUS_ROBOCZY = "roboczy"
STATUS_ZATWIERDZONA = "zatwierdzona"

#: Kolumny kwot pozycji w kolejności zapisu i odczytu. Jedna lista nazw służy
#: do INSERT-a, SELECT-a i budowy `PozycjaListy`, więc dodanie kwoty to zmiana
#: w jednym miejscu plus migracja.
KWOTY_POZYCJI: tuple[str, ...] = (
    "brutto",
    "podstawa_spoeczna",
    "emerytalne_ubezpieczonego",
    "rentowe_ubezpieczonego",
    "chorobowe_ubezpieczonego",
    "podstawa_zdrowotnej",
    "zdrowotna",
    "kup",
    "podstawa_pit",
    "zaliczka",
    "netto",
    "emerytalne_platnika",
    "rentowe_platnika",
    "wypadkowe_platnika",
    "fp_fs",
    "fgsp",
    "koszt_pracodawcy",
)

_KOLUMNY_POZYCJI = (
    "id",
    "lista_plac_id",
    "umowa_placowa_id",
    *KWOTY_POZYCJI,
    "kod_tytulu",
)


@dataclass(frozen=True)
class ListaPlac:
    """Dokument listy płac za jeden miesiąc należności."""

    id: int
    miesiac_naleznosci: str
    data_wyplaty: date
    numer: str
    status: str
    nieobecnosci: str
    kpir_wpis_id: int | None
    dekret_id: int | None
    zatwierdzono_dnia: date | None = None


@dataclass(frozen=True)
class PozycjaListy:
    """Jedna umowa na liście ze wszystkimi kwotami wyniku (po zaokrągleniach)."""

    id: int
    lista_plac_id: int
    umowa_id: int

    brutto: Decimal
    podstawa_spoeczna: Decimal
    emerytalne_ubezpieczonego: Decimal
    rentowe_ubezpieczonego: Decimal
    chorobowe_ubezpieczonego: Decimal
    podstawa_zdrowotnej: Decimal
    zdrowotna: Decimal
    kup: Decimal
    podstawa_pit: Decimal
    zaliczka: Decimal
    netto: Decimal
    emerytalne_platnika: Decimal
    rentowe_platnika: Decimal
    wypadkowe_platnika: Decimal
    fp_fs: Decimal
    fgsp: Decimal
    koszt_pracodawcy: Decimal

    kod_tytulu: str | None


def wstaw_liste(
    conn: sqlite3.Connection,
    *,
    miesiac_naleznosci: str,
    data_wyplaty: date,
    numer: str,
    nieobecnosci: str = "brak",
) -> int:
    kursor = conn.execute(
        "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, numer, nieobecnosci) "
        "VALUES (?, ?, ?, ?)",
        (miesiac_naleznosci, data_wyplaty.isoformat(), numer.strip(), nieobecnosci),
    )
    return wymagany_lastrowid(kursor)


def _z_wiersza_listy(w: tuple) -> ListaPlac:
    return ListaPlac(
        id=int(w[0]),
        miesiac_naleznosci=w[1],
        data_wyplaty=date.fromisoformat(w[2]),
        numer=w[3],
        status=w[4],
        nieobecnosci=w[5],
        kpir_wpis_id=None if w[6] is None else int(w[6]),
        dekret_id=None if w[7] is None else int(w[7]),
        zatwierdzono_dnia=None if w[8] is None else date.fromisoformat(w[8]),
    )


_SQL_LISTY = (
    "SELECT id, miesiac_naleznosci, data_wyplaty, numer, status, nieobecnosci, "
    "kpir_wpis_id, dekret_id, zatwierdzono_dnia FROM lista_plac"
)


def odczytaj_liste(conn: sqlite3.Connection, lista_id: int) -> ListaPlac | None:
    w = conn.execute(_SQL_LISTY + " WHERE id = ?", (lista_id,)).fetchone()
    return None if w is None else _z_wiersza_listy(w)


def lista_list(conn: sqlite3.Connection) -> list[ListaPlac]:
    wiersze = conn.execute(_SQL_LISTY + " ORDER BY id DESC").fetchall()
    return [_z_wiersza_listy(w) for w in wiersze]


def zatwierdz(conn: sqlite3.Connection, lista_id: int, dnia: date) -> None:
    """Status i dzień zatwierdzenia w jednym UPDATE: dzień jest dowodem dla KPiR
    (zlecenie i zarząd, art. 22 ust. 6b), więc nie może rozjechać się ze statusem."""
    conn.execute(
        "UPDATE lista_plac SET status = ?, zatwierdzono_dnia = ? WHERE id = ?",
        (STATUS_ZATWIERDZONA, dnia.isoformat(), lista_id),
    )


def ustaw_kpir_wpis(conn: sqlite3.Connection, lista_id: int, kpir_wpis_id: int) -> None:
    """Wiąże listę z wpisem KPiR. CHECK w tabeli zabrania drugiego wiązania (dekretu)."""
    conn.execute(
        "UPDATE lista_plac SET kpir_wpis_id = ? WHERE id = ?", (kpir_wpis_id, lista_id)
    )


def ustaw_dekret(conn: sqlite3.Connection, lista_id: int, dekret_id: int) -> None:
    """Wiąże listę z dekretem ksiąg handlowych. CHECK w tabeli zabrania drugiego wiązania (KPiR)."""
    conn.execute("UPDATE lista_plac SET dekret_id = ? WHERE id = ?", (dekret_id, lista_id))


def wstaw_pozycje(
    conn: sqlite3.Connection,
    *,
    lista_plac_id: int,
    umowa_id: int,
    kwoty: dict[str, Decimal],
) -> int:
    """Zapisuje pozycję z kwotami `place.obliczenia.WynikPozycji` jako słownikiem
    po nazwach z `KWOTY_POZYCJI`. Kod tytułu wstawia dopiero zatwierdzenie."""
    kolumny = ", ".join(KWOTY_POZYCJI)
    placeholdery = ", ".join("?" for _ in KWOTY_POZYCJI)
    wartosci = [str(kwoty[nazwa]) for nazwa in KWOTY_POZYCJI]
    kursor = conn.execute(
        f"INSERT INTO pozycja_listy_plac (lista_plac_id, umowa_placowa_id, {kolumny}) "
        f"VALUES (?, ?, {placeholdery})",
        (lista_plac_id, umowa_id, *wartosci),
    )
    return wymagany_lastrowid(kursor)


def ustaw_kod_tytulu(conn: sqlite3.Connection, pozycja_id: int, kod_tytulu: str) -> None:
    conn.execute(
        "UPDATE pozycja_listy_plac SET kod_tytulu = ? WHERE id = ?",
        (kod_tytulu, pozycja_id),
    )


def _z_wiersza_pozycji(w: tuple) -> PozycjaListy:
    wartosci = {
        nazwa: Decimal(w[indeks])
        for indeks, nazwa in enumerate(KWOTY_POZYCJI, start=3)
    }
    return PozycjaListy(
        id=int(w[0]),
        lista_plac_id=int(w[1]),
        umowa_id=int(w[2]),
        **wartosci,
        kod_tytulu=None if w[-1] is None else str(w[-1]),
    )


def pozycje_listy(conn: sqlite3.Connection, lista_id: int) -> list[PozycjaListy]:
    wiersze = conn.execute(
        "SELECT " + ", ".join(_KOLUMNY_POZYCJI)
        + " FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id",
        (lista_id,),
    ).fetchall()
    return [_z_wiersza_pozycji(w) for w in wiersze]


def narastajaco_osoby(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    *,
    rok: int,
    wedlug: str,
) -> tuple[Decimal, Decimal]:
    """(suma brutto, suma podstawy społecznej) osoby z POZYCJI LIST
    ZATWIERDZONYCH, narastająco w roku kalendarzowym.

    `wedlug` rozstrzyga, który rok liczy dana kwota: 'data_wyplaty' dla
    przychodów PIT (przychód powstaje w dniu wypłaty) albo
    'miesiac_naleznosci' dla podstawy składki 30-krotności (składka jest
    za miesiąc należności). Pozycje list roboczych nie trafiają do sumy —
    przepisy progów liczą przychody nabyte, nie zapowiedziane; przed
    zatwierdzeniem listy jej pozycje dochodzą osobno.
    """
    if wedlug not in ("data_wyplaty", "miesiac_naleznosci"):
        raise ValueError(f"Nieznana kolumna roku: {wedlug!r}.")
    # Suma kwot dziesiętnych idzie w Pythonie: SUM() w SQLite zamienia
    # teksty na liczby binarne i grosze mogłyby się rozjechać.
    wiersze = conn.execute(
        "SELECT p.brutto, p.podstawa_spoeczna "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' "
        f"AND substr(l.{wedlug}, 1, 4) = ? "
        "AND p.umowa_placowa_id IN "
        "(SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?)",
        (str(rok), ubezpieczony_id),
    ).fetchall()
    return (
        sum((Decimal(w[0]) for w in wiersze), Decimal(0)),
        sum((Decimal(w[1]) for w in wiersze), Decimal(0)),
    )
