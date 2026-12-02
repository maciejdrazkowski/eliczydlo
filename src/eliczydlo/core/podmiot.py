"""Podmiot, do którego należy ta baza.

Topologia multi-podmiot rozstrzygnięta wedle zasady:
OSOBNA BAZA NA PODMIOT. Baza ma więc dokładnie jednego
właściciela, zapisanego w tabeli `podmiot` (migracja 0016).

Ten moduł istnieje po to, żeby dało się odmówić zapisu do cudzej bazy.
Pomyłka jest realna i tania do popełnienia: `config.toml [sciezki]
baza_danych` wskazujące nie ten plik, skrót na pulpicie skopiowany
między firmami, przywrócony backup spółki otwarty w kontekście
działalności jednoosobowej. Skutkiem jest faktura w cudzej księdze
podatkowej — czyli błąd, którego nie widać, bo wszystko „działa".

Moduł sam NICZEGO nie zapisuje poza `zapisz_podmiot`, wołanym wyłącznie
z warstwy `uslugi/` (patrz `uslugi.podmiot.zapewnij_podmiot`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


class PodmiotError(RuntimeError):
    """Wspólna nadklasa błędów tożsamości bazy."""


class BrakPodmiotuError(PodmiotError):
    """Baza nie ma zapisanego właściciela.

    Stan normalny wyłącznie dla bazy świeżo po migracjach — pierwsze
    otwarcie przez `uslugi.podmiot.zapewnij_podmiot` go likwiduje."""


class NiezgodnyPodmiotError(PodmiotError):
    """Baza należy do innego podmiotu niż ten, w którego imieniu
    działamy."""


@dataclass(frozen=True)
class Podmiot:
    entity_id: str
    nazwa: str
    utworzono_ts: str


def wczytaj(conn: sqlite3.Connection) -> Podmiot | None:
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT entity_id, nazwa, utworzono_ts FROM podmiot WHERE id = 1"
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        return None
    return Podmiot(
        entity_id=wiersz["entity_id"],
        nazwa=wiersz["nazwa"],
        utworzono_ts=wiersz["utworzono_ts"],
    )


def zapisz_podmiot(conn: sqlite3.Connection, entity_id: str, nazwa: str) -> None:
    """Zapisuje właściciela bazy. Nie commituje — należy do transakcji
    wołającego (`uslugi.podmiot.zapewnij_podmiot`)."""
    conn.execute(
        "INSERT INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, ?)",
        (entity_id, nazwa),
    )


def wymagaj_zgodny(conn: sqlite3.Connection, entity_id: str) -> Podmiot:
    """Przepuszcza tylko wtedy, gdy baza należy do `entity_id`.

    Komunikat wymienia OBA identyfikatory, bo w chwili pomyłki jedyne
    użyteczne pytanie brzmi „to która to jest baza" — sama informacja o
    niezgodności zostawia użytkownika bez odpowiedzi."""
    podmiot = wczytaj(conn)
    if podmiot is None:
        raise BrakPodmiotuError(
            "Ta baza nie ma zapisanego właściciela. Otwórz ją raz przez "
            "program (CLI albo okno), żeby zapisał podmiot z config.toml."
        )
    if podmiot.entity_id != entity_id:
        raise NiezgodnyPodmiotError(
            f"Ta baza należy do podmiotu {podmiot.entity_id} ({podmiot.nazwa}), "
            f"a polecenie przyszło w imieniu {entity_id}.\n"
            "ZAPIS ODMÓWIONY — inaczej dokument trafiłby do księgi innej "
            "firmy.\n"
            "Sprawdź, który config.toml jest w użyciu (`--config`, "
            "zmienna środowiskowa ELICZYDLO_CONFIG) i jego `[sciezki] "
            "baza_danych`, albo skrót, którym uruchomiono program."
        )
    return podmiot
