"""Identyfikatory zbiorcze KSeF dla faktur zakupu (art. 108g ust. 1 ustawy o VAT).

Sprzedawca generuje identyfikator zbiorczy dla kilku swoich faktur (`POST
/collective-identifiers`). Nabywca nie generuje go, tylko czyta z API: listę
identyfikatorów dla numeru KSeF daje `GET /collective-identifiers/ksef/{ksefNumber}`,
a członków identyfikatora `POST /collective-identifiers/invoices`. Zapisujemy członków,
bo tytuł przelewu wolno złożyć z identyfikatora tylko wtedy, gdy obejmuje dokładnie
te faktury, które płacimy.

Wołane z `ksef pull` po zapisie nowych faktur. Błąd API zostaje w wyniku i nie
przerywa pobierania faktur, które już są w bazie.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx

from eliczydlo.bledy import KsefError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksef import auth, ponawianie
from eliczydlo.ksef.auth import SesjaKSeF

_ROZMIAR_STRONY = 100
_IDENTYFIKATOROW_W_ZAPYTANIU = 10  # limit API na jedno zapytanie o członków
#: Faktura bez identyfikatora wraca do sprawdzania co dzień, dopóki jest świeża. Dostawca
#: może wygenerować identyfikator po wystawieniu, więc jednorazowe sprawdzenie by go minęło.
#: Starsze faktury nie wracają, żeby każde pobranie nie odpytywało całego archiwum.
_SWIEZE_FAKTURY_DNI = 90


@dataclass
class WynikZbiorczych:
    sprawdzone: int = 0
    z_identyfikatorem: int = 0
    #: Pierwszy błąd API przerywa pętlę: kolejne wywołania padłyby tak samo.
    bledy: list[str] = field(default_factory=list)


def do_sprawdzenia(conn: sqlite3.Connection, dzisiaj: date) -> list[str]:
    """Numery KSeF faktur zakupu do sprawdzenia dziś: jeszcze nie sprawdzone, albo bez
    identyfikatora, sprawdzone w innym dniu i wystawione w ostatnich 90 dniach."""
    dzis = dzisiaj.isoformat()
    swieze_od = (dzisiaj - timedelta(days=_SWIEZE_FAKTURY_DNI)).isoformat()
    wiersze = conn.execute(
        """
        SELECT f.nr_ksef
          FROM faktura_zakupu AS f
         WHERE f.zbiorcze_sprawdzono IS NULL
            OR (f.zbiorcze_sprawdzono < ?
                AND f.data_wystawienia >= ?
                AND NOT EXISTS (
                    SELECT 1 FROM ksef_identyfikator_zbiorczy AS z
                     WHERE z.nr_ksef = f.nr_ksef))
         ORDER BY f.data_wystawienia, f.nr_ksef
        """,
        (dzis, swieze_od),
    ).fetchall()
    return [w[0] for w in wiersze]


def _identyfikatory_faktury(
    http: httpx.Client, base_url: str, sesja: SesjaKSeF, nr_ksef: str, conn: sqlite3.Connection
) -> list[str]:
    wynik: list[str] = []
    kursor: str | None = None
    while True:
        naglowki = dict(sesja.naglowek_autoryzacji)
        if kursor is not None:
            naglowki["x-continuation-token"] = kursor
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/collective-identifiers/ksef/{nr_ksef}",
                headers=naglowki,
                params={"pageSize": _ROZMIAR_STRONY},
            ),
            metoda="GET",
            sciezka="/collective-identifiers/ksef/{ksefNumber}",
            wyjatek=_blad_zbiorczych,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(
                f"GET /collective-identifiers/ksef/{nr_ksef} nieudane ({r.status_code}): {r.text}",
                kod="ksef.zbiorcze",
            )
        dane = r.json()
        wynik.extend(i["collectiveIdentifierNumber"] for i in dane.get("collectiveIdentifiers", []))
        kursor = dane.get("continuationToken")
        if not kursor:
            return wynik


def _czlonkowie(
    http: httpx.Client, base_url: str, sesja: SesjaKSeF, identyfikatory: list[str], conn: sqlite3.Connection
) -> list[tuple[str, str]]:
    """Pary `(identyfikator, nr_ksef)` dla podanych identyfikatorów, ze stronicowaniem."""
    pary: list[tuple[str, str]] = []
    for start in range(0, len(identyfikatory), _IDENTYFIKATOROW_W_ZAPYTANIU):
        paczka = identyfikatory[start : start + _IDENTYFIKATOROW_W_ZAPYTANIU]
        kursor: str | None = None
        while True:
            naglowki = dict(sesja.naglowek_autoryzacji)
            if kursor is not None:
                naglowki["x-continuation-token"] = kursor
            r = ponawianie.wywolaj_z_ponowieniem(
                lambda: http.post(
                    f"{base_url}/collective-identifiers/invoices",
                    json={"collectiveIdentifierNumbers": paczka},
                    headers=naglowki,
                    params={"pageSize": _ROZMIAR_STRONY},
                ),
                metoda="POST",
                sciezka="/collective-identifiers/invoices",
                wyjatek=_blad_zbiorczych,
                conn=conn,
            )
            if r.status_code >= 400:
                raise KsefError(
                    f"POST /collective-identifiers/invoices nieudane ({r.status_code}): {r.text}",
                    kod="ksef.zbiorcze",
                )
            dane = r.json()
            for faktura in dane.get("invoices", []):
                pary.append((faktura["collectiveIdentifierNumber"], faktura["ksefNumber"]))
            kursor = dane.get("continuationToken")
            if not kursor:
                break
    return pary


def _blad_zbiorczych(_odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    return KsefError(komunikat, kod="ksef.zbiorcze")


def uzupelnij(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    srodowisko: str,
    dzisiaj: date,
) -> tuple[SesjaKSeF, WynikZbiorczych]:
    """Sprawdza identyfikatory zbiorcze dla faktur zakupu z `do_sprawdzenia` i zapisuje
    członków każdego znalezionego identyfikatora. Zwraca odświeżoną sesję (token mógł
    wygasnąć w trakcie) i wynik."""
    wynik = WynikZbiorczych()
    czlonkowie_znanych: set[str] = set()
    for nr_ksef in do_sprawdzenia(conn, dzisiaj):
        sesja = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko=srodowisko, client=http, conn=conn)
        try:
            identyfikatory = _identyfikatory_faktury(http, base_url, sesja, nr_ksef, conn)
            do_pobrania = [i for i in dict.fromkeys(identyfikatory) if i not in czlonkowie_znanych]
            pary = _czlonkowie(http, base_url, sesja, do_pobrania, conn) if do_pobrania else []
        except KsefError as blad:
            wynik.bledy.append(f"{nr_ksef}: {blad}")
            break
        czlonkowie_znanych.update(do_pobrania)
        with transakcja(conn):
            for identyfikator, czlonek in pary:
                conn.execute(
                    "INSERT OR IGNORE INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
                    (identyfikator, czlonek),
                )
            conn.execute(
                "UPDATE faktura_zakupu SET zbiorcze_sprawdzono = ? WHERE nr_ksef = ?",
                (dzisiaj.isoformat(), nr_ksef),
            )
        wynik.sprawdzone += 1
        if identyfikatory:
            wynik.z_identyfikatorem += 1
    return sesja, wynik
