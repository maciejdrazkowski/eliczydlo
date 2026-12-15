"""Zmiana danych JDG w CEIDG i w zgłoszeniu identyfikacyjnym NIP-8: data zdarzenia i termin.

Człowiek podaje datę zmiany danych. Data trafia do dziennika zdarzeń podmiotu, wzorem
potwierdzenia zer w JPK_KR_PD. Termin liczy `terminy`, a `uslugi.skrzynka.terminy_podmiotu`
dokłada go do terminów nieprzesuwanych: art. 12 Ordynacji podatkowej dotyczy terminów
podatkowych, a zgłoszeń do CEIDG i NIP-8 nie przesuwa się na dzień roboczy.

Liczba dni i jej podstawa są w rejestrze reguł (`podatki.rejestr_regul`), nie w tym module.
Jedna zmiana daje dwa terminy o tej samej dacie: wniosek w CEIDG i zgłoszenie NIP-8. Program
nie wie, którego z nich wymaga konkretna zmiana (np. samego rachunku), więc pokazuje oba.

Spółka tej drogi nie ma: jej zmiany idą do KRS, a termin liczy się w `_terminy_spolki`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

OPERACJA = "podmiot.zmiana_danych"
ENCJA = "zmiana_danych_podmiotu"

#: Zgłoszenie i klucz reguły, z której bierze się liczba dni.
_ZGLOSZENIA: tuple[tuple[str, str], ...] = (
    (rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, "Wniosek o zmianę wpisu w CEIDG"),
    (rejestr_regul.ZMIANA_DANYCH_NIP_TERMIN_DNI, "Zgłoszenie aktualizacyjne NIP-8"),
)


def zapisz(cfg: Konfiguracja, conn: sqlite3.Connection, data_zmiany: date, *, kontekst: Kontekst) -> date:
    """Wpisuje w dzienniku datę zmiany danych JDG. Ta sama data druga raz to odmowa."""
    if prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "Zmiana danych w CEIDG i NIP-8 dotyczy JDG. Spółka zgłasza zmiany do KRS.",
            kod="podmiot.zmiana_danych_tylko_jdg",
        )
    with transakcja(conn):
        if data_zmiany in _daty(conn):
            raise NieprawidloweDaneError(
                f"Zmiana z dnia {data_zmiany:%d.%m.%Y} jest już wpisana w dzienniku.",
                kod="podmiot.zmiana_danych_juz_wpisana",
            )
        dziennik.zapisz(conn, OPERACJA, ENCJA, dane_po={"data_zmiany": data_zmiany.isoformat()})
    return data_zmiany


def terminy(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy zgłoszeń po wpisanych zmianach, w formie dla `terminy_jednorazowe_nieprzesuwane`."""
    wynik: list[tuple[date, str]] = []
    for data_zmiany in _daty(conn):
        for klucz, zgloszenie in _ZGLOSZENIA:
            dni = int(rejestr_regul.wartosc(klucz, data_zmiany))
            wynik.append(
                (
                    data_zmiany + timedelta(days=dni),
                    f"{zgloszenie} po zmianie danych z {data_zmiany:%d.%m.%Y} ({dni} dni od zmiany)",
                )
            )
    return wynik


def _daty(conn: sqlite3.Connection) -> list[date]:
    wpisy = dziennik.wpisy(conn, encja=ENCJA)
    return [
        date.fromisoformat(_dane_po(wpis)["data_zmiany"])
        for wpis in wpisy
        if wpis["operacja"] == OPERACJA
    ]


def _dane_po(wpis: sqlite3.Row) -> dict[str, str]:
    dane: dict[str, str] = json.loads(wpis["dane_po"])
    return dane
