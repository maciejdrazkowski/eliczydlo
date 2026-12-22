"""Straty z lat ubiegłych spółki (art. 7 ust. 5 ustawy o CIT): ewidencja i limity.

Tabele z migracji 0172: `cit_strata` (strata roku powstania, wpisana przez człowieka
albo zapisana po zamknięciu roku) i `cit_odliczenie_straty` (kwota odliczona w roku).
Jedno odliczenie na rok i stratę.

Limity z rejestru reguł (`CIT_STRATA_*`): w roku najwyżej 50% straty (pkt 1), a jednorazowo
najwyżej 5 000 000 zł (pkt 2), i to raz dla danej straty. Brzmienie obowiązuje dla strat z lat
podatkowych rozpoczynających się po 31.12.2018 (art. 38 ust. 2 ustawy zmieniającej DU/2018/2244);
straty starsze program odmawia, bo ich brzmienia nie ma w rejestrze. Obie drogi wolno łączyć w dowolnej
kolejności lat okresu, a odliczenie jest możliwe w ciągu pięciu lat po roku powstania. Po
jednorazowym nieodliczona reszta rozlicza się w kolejnych latach, w każdym najwyżej 50% straty,
aż do wyczerpania. Suma odliczeń nie przekracza straty.

Kwota odliczenia zawsze mieści się w dochodzie roku. Tę kontrolę robi generator
zeznania (`uslugi.cit8`), bo tu nie ma dochodu."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul

_ZERO = Decimal(0)
_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class Strata:
    id: int
    rok_powstania: int
    kwota: Decimal


@dataclass(frozen=True)
class Odliczenie:
    id: int
    strata_id: int
    rok: int
    kwota: Decimal
    jednorazowe: bool


def reguly(rok_powstania: int) -> tuple[Decimal, Decimal, int]:
    """(udział w roku, limit jednorazowy, liczba lat) dla straty z `rok_powstania`.

    Brzmienie art. 7 ust. 5 zależy od roku powstania straty, nie od roku odliczenia. Straty z lat
    przed 2019 r. odmawiają: ich brzmienia program nie ma w rejestrze i nie zgaduje go."""
    if rok_powstania < 2019:
        raise PodatkiError(
            f"Strata z {rok_powstania} r. powstała przed 1.01.2019 r. Program nie ma brzmienia art. 7 ust. 5 "
            "dla tej straty (art. 38 ust. 2 ustawy zmieniającej DU/2018/2244), więc nie liczy jej odliczeń.",
            kod="podatki.cit_strata_sprzed_2019",
        )
    dzien = date(rok_powstania, 12, 31)
    udzial = rejestr_regul.wartosc(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, dzien)
    limit = rejestr_regul.wartosc(rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, dzien)
    lata = int(rejestr_regul.wartosc(rejestr_regul.CIT_STRATA_LATA, dzien))
    return udzial, limit, lata


def wczytaj_straty(conn: sqlite3.Connection) -> tuple[Strata, ...]:
    """Wszystkie straty CIT, rok powstania rosnąco."""
    return tuple(
        Strata(id=int(w[0]), rok_powstania=int(w[1]), kwota=Decimal(w[2]) / 100)
        for w in conn.execute(
            "SELECT id, rok_powstania, kwota_grosze FROM cit_strata ORDER BY rok_powstania"
        ).fetchall()
    )


def odliczenia(conn: sqlite3.Connection) -> tuple[Odliczenie, ...]:
    """Wszystkie odliczenia strat CIT, rok odliczenia rosnąco."""
    return tuple(
        Odliczenie(
            id=int(w[0]),
            strata_id=int(w[1]),
            rok=int(w[2]),
            kwota=Decimal(w[3]) / 100,
            jednorazowe=bool(w[4]),
        )
        for w in conn.execute(
            "SELECT id, strata_id, rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty "
            "ORDER BY rok, id"
        ).fetchall()
    )


def odliczenia_roku(conn: sqlite3.Connection, rok: int) -> tuple[tuple[Strata, Decimal, Decimal], ...]:
    """Dla każdej straty odliczanej w `rok`: (strata, kwota odliczona w tym roku,
    suma odliczeń tej straty w latach przed `rok`)."""
    straty = {s.id: s for s in wczytaj_straty(conn)}
    wszystkie = odliczenia(conn)
    wynik: list[tuple[Strata, Decimal, Decimal]] = []
    for o in wszystkie:
        if o.rok != rok:
            continue
        wczesniej = sum((x.kwota for x in wszystkie if x.strata_id == o.strata_id and x.rok < rok), _ZERO)
        wynik.append((straty[o.strata_id], o.kwota, wczesniej))
    return tuple(wynik)


def maks_odliczenie(strata: Strata, istniejace: Sequence[Odliczenie], rok: int, *, jednorazowe: bool) -> Decimal:
    """Najwyższa kwota, jaką wolno odliczyć za `rok` przy `istniejących` odliczeniach tej straty
    (innych lat). Zero, gdy nic nie wolno: rok poza oknem, strata wyczerpana, a jednorazowe, gdy
    ta strata ma już swoje jednorazowe odliczenie."""
    udzial, limit, lata = reguly(strata.rok_powstania)
    if not strata.rok_powstania < rok <= strata.rok_powstania + lata:
        return _ZERO
    pozostalo = strata.kwota - sum((o.kwota for o in istniejace), _ZERO)
    if pozostalo <= _ZERO:
        return _ZERO
    if jednorazowe:
        if any(o.jednorazowe for o in istniejace):
            return _ZERO
        return min(limit, pozostalo)
    # Limit 50% liczy się od pierwotnej straty, także gdy część straty poszła już jednorazowo.
    polowa = (strata.kwota * udzial).quantize(_GROSZ, rounding=ROUND_DOWN)
    return min(polowa, pozostalo)


def sprawdz_odliczenie(
    strata: Strata, istniejace: Sequence[Odliczenie], *, rok: int, kwota: Decimal, jednorazowe: bool
) -> None:
    """Odmawia odliczenia łamiącego limit (art. 7 ust. 5). Komunikat podaje przepis i dopuszczalną kwotę."""
    if kwota <= _ZERO:
        raise PodatkiError("Kwota odliczenia straty musi być dodatnia.", kod="podatki.cit_strata_kwota")
    if any(o.rok == rok for o in istniejace):
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma już odliczenie za {rok}. Jedno odliczenie na rok i stratę.",
            kod="podatki.cit_strata_duplikat",
        )
    _, _, lata = reguly(strata.rok_powstania)
    if not strata.rok_powstania < rok <= strata.rok_powstania + lata:
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} nie może być odliczona za {rok}: art. 7 ust. 5 "
            f"pozwala na {lata} kolejnych lat po roku powstania.",
            kod="podatki.cit_strata_poza_okresem",
        )
    if jednorazowe and any(o.jednorazowe for o in istniejace):
        pierwsze = next(o for o in istniejace if o.jednorazowe)
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma już jednorazowe odliczenie za {pierwsze.rok}. "
            "Jednorazowe odliczenie (art. 7 ust. 5 pkt 2) można wykorzystać raz dla jednej straty.",
            kod="podatki.cit_strata_jednorazowe_drugi_raz",
        )
    dopuszczalna = maks_odliczenie(strata, istniejace, rok, jednorazowe=jednorazowe)
    if kwota > dopuszczalna:
        udzial, limit, _lata = reguly(strata.rok_powstania)
        limit_tekst = f"{int(limit):,}".replace(",", " ")
        udzial_tekst = format((udzial * 100).normalize(), "f")
        podstawa = (
            f"art. 7 ust. 5 pkt 2: jednorazowo do {limit_tekst} zł" if jednorazowe
            else f"art. 7 ust. 5: w roku do {udzial_tekst}% straty"
        )
        raise PodatkiError(
            f"Odliczenie {kwota} zł straty z {strata.rok_powstania} za {rok} przekracza dopuszczalne "
            f"{dopuszczalna} zł ({podstawa}).",
            kod="podatki.cit_strata_limit",
        )
