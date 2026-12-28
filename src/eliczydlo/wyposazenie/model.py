"""Ewidencja wyposażenia — zapis i odczyt pozycji.

## Po co to istnieje

Wyposażenie to rzeczowe składniki majątku związane z działalnością,
niezaliczone do środków trwałych (rozporządzenie w sprawie PKPiR, Dz.U.
2025 poz. 1299, objaśnienie 13 do załącznika, kolumna 15). Wydatek na
nie wchodzi do księgi zwykłym zakupem; ten moduł prowadzi osobny rejestr
RZECZY: kiedy kupiona, kiedy przyjęta do używania, na jakim dowodzie, za
ile.

## Czego ten moduł nie robi

Nie księguje niczego w KPiR i nie dotyka środków trwałych. Rozporządzenie
nie nakłada obowiązku takiej ewidencji i nie podaje jej wzoru (sprawdzone
w ELI), więc zestaw pól pochodzi z polecenia właściciela.

## Brak wartości domyślnych

`zapisz` przyjmuje pola jako `None`, żeby brak był odmową z komunikatem
wskazującym pole, a nie wyjątkiem z `TypeError`. Żadne pole nie ma
wartości zastępczej: data przyjęcia „na dziś" albo dowód „brak" byłyby
wymyśleniem treści ewidencji (reguła 5 README)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import parsuj_kwote

_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class Wyposazenie:
    """Jedna pozycja ewidencji wyposażenia."""

    id: int
    lp: int
    data_nabycia: str
    data_przyjecia: str
    numer_dowodu_zakupu: str
    nazwa: str
    cena_nabycia: str
    data_likwidacji: str | None
    przyczyna_likwidacji: str | None
    uwagi: str | None


def _brak(pole: str, flaga: str, wskazowka: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(
        f"Brak pola „{pole}”. Program nie wpisuje wartości domyślnej.\n"
        f"CO ZROBIĆ: podaj {flaga} — {wskazowka}."
    )


def _data(wartosc: str | None, pole: str, flaga: str, wskazowka: str) -> date:
    if wartosc is None or not wartosc.strip():
        raise _brak(pole, flaga, wskazowka)
    try:
        return date.fromisoformat(wartosc.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Pole „{pole}” ma wartość {wartosc!r}, która nie jest datą "
            "'RRRR-MM-DD'.\n"
            f"CO ZROBIĆ: podaj {flaga} w formacie 'RRRR-MM-DD', np. 2026-09-15.", kod="wyposazenie.zle_dane"
        ) from None


def _tekst(wartosc: str | None, pole: str, flaga: str, wskazowka: str) -> str:
    if wartosc is None or not wartosc.strip():
        raise _brak(pole, flaga, wskazowka)
    return wartosc.strip()


def _cena(wartosc: str | None) -> str:
    flaga = "--cena"
    wskazowka = "cenę nabycia albo koszt wytworzenia z dowodu zakupu, np. 1299,00"
    if wartosc is None or not wartosc.strip():
        raise _brak("cena nabycia", flaga, wskazowka)
    try:
        kwota = parsuj_kwote(wartosc)
    except NieprawidloweDaneError as blad:
        raise NieprawidloweDaneError(
            f"{blad}\nCO ZROBIĆ: podaj {flaga} jako kwotę z dowodu zakupu.", kod="wyposazenie.zle_dane"
        ) from None
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Cena nabycia {wartosc!r} nie jest dodatnia.\n"
            f"CO ZROBIĆ: podaj {flaga} — {wskazowka}.", kod="wyposazenie.zle_dane"
        )
    if kwota != kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP):
        raise NieprawidloweDaneError(
            f"Cena nabycia {wartosc!r} ma więcej niż dwa miejsca po przecinku.\n"
            "CO ZROBIĆ: przepisz kwotę z dowodu zakupu co do grosza; program "
            "nie zaokrągla ceny sam.", kod="wyposazenie.zle_dane"
        )
    return f"{kwota.quantize(_GROSZ):.2f}"


def zapisz(
    conn: sqlite3.Connection,
    *,
    data_nabycia: str | None,
    data_przyjecia: str | None,
    numer_dowodu_zakupu: str | None,
    nazwa: str | None,
    cena_nabycia: str | None,
    uwagi: str | None = None,
) -> int:
    """Dopisuje pozycję ewidencji. Zwraca `id` wiersza.

    Liczba porządkowa to kolejny numer po największym dotychczasowym —
    pozycje nie są renumerowane. Wołający zapewnia transakcję."""
    nabycie = _data(
        data_nabycia,
        "data nabycia",
        "--data-nabycia",
        "datę z dowodu zakupu (albo datę wytworzenia)",
    )
    przyjecie = _data(
        data_przyjecia,
        "data przyjęcia",
        "--data-przyjecia",
        "datę przyjęcia wyposażenia do używania w działalności",
    )
    if przyjecie < nabycie:
        raise NieprawidloweDaneError(
            f"Data przyjęcia {przyjecie.isoformat()} jest wcześniejsza niż data "
            f"nabycia {nabycie.isoformat()}.\n"
            "CO ZROBIĆ: sprawdź obie daty na dowodzie zakupu i w protokole "
            "przyjęcia.", kod="wyposazenie.zle_dane"
        )
    dowod = _tekst(
        numer_dowodu_zakupu,
        "numer dowodu zakupu",
        "--dowod",
        "numer faktury albo innego dowodu zakupu",
    )
    nazwa_czysta = _tekst(
        nazwa, "nazwa", "--nazwa", "nazwę wyposażenia, np. 'Monitor 27 cali'"
    )
    cena = _cena(cena_nabycia)

    lp = int(
        conn.execute("SELECT COALESCE(MAX(lp), 0) + 1 FROM wyposazenie").fetchone()[0]
    )
    kursor = conn.execute(
        """
        INSERT INTO wyposazenie (
            lp, data_nabycia, data_przyjecia, numer_dowodu_zakupu, nazwa,
            cena_nabycia, uwagi
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            lp,
            nabycie.isoformat(),
            przyjecie.isoformat(),
            dowod,
            nazwa_czysta,
            cena,
            uwagi.strip() if uwagi and uwagi.strip() else None,
        ),
    )
    id_wiersza = kursor.lastrowid
    assert id_wiersza is not None
    return id_wiersza


def zlikwiduj(
    conn: sqlite3.Connection,
    *,
    wyposazenie_id: int | None,
    data_likwidacji: str | None,
    przyczyna: str | None,
) -> None:
    """Zapisuje likwidację pozycji. Wiersz zostaje (numery `lp` się nie zmieniają); wykaz składników przestaje
    brać pozycję od dnia likwidacji. Odmowa idzie PRZED zapisem. Wołający zapewnia transakcję."""
    if wyposazenie_id is None:
        raise NieprawidloweDaneError(
            "Brak numeru pozycji wyposażenia do likwidacji.\n"
            "CO ZROBIĆ: podaj --id pozycji ewidencji wyposażenia.",
            kod="wyposazenie.zle_dane",
        )
    wiersz = conn.execute(
        "SELECT data_przyjecia, data_likwidacji FROM wyposazenie WHERE id = ?", (wyposazenie_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma pozycji wyposażenia o numerze {wyposazenie_id}.\n"
            "CO ZROBIĆ: sprawdź numer id pozycji ewidencji wyposażenia.",
            kod="wyposazenie.zle_dane",
        )
    if wiersz[1] is not None:
        raise NieprawidloweDaneError(
            f"Pozycja {wyposazenie_id} jest już zlikwidowana od {wiersz[1]}.\n"
            "CO ZROBIĆ: nie likwiduj jej drugi raz.",
            kod="wyposazenie.zle_dane",
        )
    dzien = _data(
        data_likwidacji,
        "data likwidacji",
        "--data",
        "dzień, w którym wyposażenie przestało być używane",
    )
    przyjecie = date.fromisoformat(wiersz[0])
    if dzien < przyjecie:
        raise NieprawidloweDaneError(
            f"Data likwidacji {dzien.isoformat()} jest wcześniejsza niż data przyjęcia {przyjecie.isoformat()}.\n"
            "CO ZROBIĆ: sprawdź obie daty w protokole przyjęcia i w dokumencie likwidacji.",
            kod="wyposazenie.zle_dane",
        )
    powod = _tekst(
        przyczyna,
        "przyczyna likwidacji",
        "--przyczyna",
        "powód, np. 'zużycie' albo 'sprzedaż'",
    )
    kursor = conn.execute(
        "UPDATE wyposazenie SET data_likwidacji = ?, przyczyna_likwidacji = ? "
        "WHERE id = ? AND data_likwidacji IS NULL",
        (dzien.isoformat(), powod, wyposazenie_id),
    )
    if kursor.rowcount != 1:
        raise NieprawidloweDaneError(
            f"Pozycji {wyposazenie_id} nie udało się zlikwidować.\n"
            "CO ZROBIĆ: sprawdź, czy nie została zlikwidowana wcześniej.",
            kod="wyposazenie.zle_dane",
        )


def lista(conn: sqlite3.Connection) -> tuple[Wyposazenie, ...]:
    """Pozycje ewidencji w kolejności liczby porządkowej."""
    wiersze = conn.execute(
        "SELECT id, lp, data_nabycia, data_przyjecia, numer_dowodu_zakupu, "
        "nazwa, cena_nabycia, data_likwidacji, przyczyna_likwidacji, uwagi "
        "FROM wyposazenie ORDER BY lp"
    ).fetchall()
    return tuple(
        Wyposazenie(
            id=r[0],
            lp=r[1],
            data_nabycia=r[2],
            data_przyjecia=r[3],
            numer_dowodu_zakupu=r[4],
            nazwa=r[5],
            cena_nabycia=r[6],
            data_likwidacji=r[7],
            przyczyna_likwidacji=r[8],
            uwagi=r[9],
        )
        for r in wiersze
    )
