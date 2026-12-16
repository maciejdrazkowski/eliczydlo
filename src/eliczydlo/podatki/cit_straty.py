"""Straty z lat ubiegłych spółki (art. 7 ust. 5 ustawy o CIT): ewidencja i limity.

Tabele z migracji 0172: `cit_strata` (strata roku powstania, wpisana przez człowieka
albo zapisana po zamknięciu roku) i `cit_odliczenie_straty` (kwota odliczona w roku).
Jedno odliczenie na rok i stratę.

Limity z rejestru reguł (`CIT_STRATA_*`): w roku najwyżej 50% straty (pkt 1) albo
jednorazowo najwyżej 5 000 000 zł (pkt 2), a odliczenie w ciągu pięciu lat po roku
powstania. Ustawa daje „albo”: strata ma jeden z tych dwóch sposobów. Odliczenie roczne
za rok X wyklucza jednorazowe za późniejszy rok, a jednorazowe wyklucza roczne za rok
wcześniejszy. Wynik nie zależy od kolejności wpisów. Po jednorazowym nieodliczona reszta
rozlicza się w kolejnych latach okresu, w każdym najwyżej 50% straty, aż do wyczerpania.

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


def reguly(rok_odliczenia: int) -> tuple[Decimal, Decimal, int]:
    """(udział w roku, limit jednorazowy, liczba lat) obowiązujące na koniec roku odliczenia."""
    dzien = date(rok_odliczenia, 12, 31)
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
    (innych lat). Zero, gdy nic nie wolno: rok poza oknem, strata wyczerpana, jednorazowe przy
    jakimkolwiek wcześniejszym odliczeniu, roczne za rok przed jednorazowym."""
    udzial, limit, lata = reguly(rok)
    if not strata.rok_powstania < rok <= strata.rok_powstania + lata:
        return _ZERO
    if not jednorazowe and any(o.jednorazowe and o.rok > rok for o in istniejace):
        return _ZERO
    pozostalo = strata.kwota - sum((o.kwota for o in istniejace), _ZERO)
    if pozostalo <= _ZERO:
        return _ZERO
    if jednorazowe:
        if istniejace:
            return _ZERO
        return min(limit, pozostalo)
    # Po jednorazowym to jest reszta z pkt 2, z tym samym limitem 50% pierwotnej straty.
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
    _, _, lata = reguly(rok)
    if not strata.rok_powstania < rok <= strata.rok_powstania + lata:
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} nie może być odliczona za {rok}: art. 7 ust. 5 "
            f"pozwala na {lata} kolejnych lat po roku powstania.",
            kod="podatki.cit_strata_poza_okresem",
        )
    if jednorazowe and istniejace:
        raise PodatkiError(
            f"Strata z {strata.rok_powstania} ma już odliczenia za inne lata. Jednorazowe odliczenie "
            "(art. 7 ust. 5 pkt 2) jest możliwe tylko jako pierwsze odliczenie tej straty, bo ustawa daje "
            "albo pkt 1, albo pkt 2.",
            kod="podatki.cit_strata_jednorazowe_po_odliczeniu",
        )
    jednorazowe_pozniej = [o for o in istniejace if o.jednorazowe and o.rok > rok]
    if not jednorazowe and jednorazowe_pozniej:
        raise PodatkiError(
            f"Odliczenie za {rok} do 50% straty z {strata.rok_powstania} jest niedopuszczalne: ta strata "
            f"ma już jednorazowe odliczenie za {jednorazowe_pozniej[0].rok}. Art. 7 ust. 5 daje albo pkt 1, "
            "albo pkt 2, a po jednorazowym wolno odliczać tylko reszty w latach następnych.",
            kod="podatki.cit_strata_zwykle_przed_jednorazowym",
        )
    dopuszczalna = maks_odliczenie(strata, istniejace, rok, jednorazowe=jednorazowe)
    if kwota > dopuszczalna:
        podstawa = (
            "art. 7 ust. 5 pkt 2: jednorazowo do 5 000 000 zł" if jednorazowe else "art. 7 ust. 5: w roku do 50% straty"
        )
        raise PodatkiError(
            f"Odliczenie {kwota} zł straty z {strata.rok_powstania} za {rok} przekracza dopuszczalne "
            f"{dopuszczalna} zł ({podstawa}).",
            kod="podatki.cit_strata_limit",
        )
