"""Wczytanie firmy z bazy: cechy z formy, profili i statusu VAT złożone w okresy oraz wspólnicy.

Każda tabela okien ma własne `od` i `do`. Okresy powstają z granic wszystkich tabel naraz,
a między granicami wszystkie wiersze są stałe, więc wynik na każdy dzień jest pełny.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from eliczydlo.silnik.firma import (
    Cechy,
    Firma,
    Forma,
    Ksiega,
    OkresCech,
    Opodatkowanie,
    StatusVat,
    Wspolnik,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po, dzien_przed


@dataclass(frozen=True, slots=True)
class _Tabele:
    formy: tuple[tuple[Okno, tuple[Forma, Ksiega]], ...]
    pit: tuple[tuple[Okno, Opodatkowanie], ...]
    cit: tuple[tuple[Okno, Opodatkowanie], ...]
    vat: tuple[tuple[Okno, StatusVat], ...]


def wczytaj_firme(conn: sqlite3.Connection) -> Firma:
    podmiot: tuple[int] | None = conn.execute("SELECT id FROM podmiot").fetchone()
    if podmiot is None:
        raise Odmowa(
            "firma.brak",
            "Firma nie ma danych podmiotu.",
            "Załóż firmę, zanim otworzysz jej księgi.",
        )
    tabele = _Tabele(
        formy=_formy(conn),
        pit=_pit(conn),
        cit=_cit(conn),
        vat=_vat(conn),
    )
    return Firma(
        id=str(podmiot[0]),
        nazwa=_nazwa(conn),
        okresy=_okresy(tabele),
        wspolnicy=_wspolnicy(conn),
    )


def _nazwa(conn: sqlite3.Connection) -> str:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT wartosc FROM ustawienie WHERE klucz = 'firma.nazwa' AND \"do\" IS NULL "
        "ORDER BY od DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        raise Odmowa(
            "firma.brak_nazwy",
            "Firma nie ma nazwy.",
            "Wpisz nazwę firmy w ustawieniach.",
        )
    return wiersz[0]


def _formy(conn: sqlite3.Connection) -> tuple[tuple[Okno, tuple[Forma, Ksiega]], ...]:
    wiersze: list[tuple[str, str, str, str | None]] = conn.execute(
        'SELECT forma, ksiega, od, "do" FROM forma_prawna ORDER BY od'
    ).fetchall()
    return tuple(
        (_okno(od, do), (Forma[forma], Ksiega[ksiega])) for forma, ksiega, od, do in wiersze
    )


def _pit(conn: sqlite3.Connection) -> tuple[tuple[Okno, Opodatkowanie], ...]:
    wiersze: list[tuple[str, str, str | None]] = conn.execute(
        'SELECT forma, od, "do" FROM profil_pit ORDER BY od'
    ).fetchall()
    return tuple((_okno(od, do), Opodatkowanie[forma]) for forma, od, do in wiersze)


def _cit(conn: sqlite3.Connection) -> tuple[tuple[Okno, Opodatkowanie], ...]:
    wiersze: list[tuple[str, str, str | None]] = conn.execute(
        'SELECT status, od, "do" FROM profil_cit ORDER BY od'
    ).fetchall()
    # Estoński CIT to status „ryczalt”, bo profil_cit nie ma osobnej kolumny na opodatkowanie.
    return tuple(
        (
            _okno(od, do),
            Opodatkowanie.CIT_ESTONSKI if status == "ryczalt" else Opodatkowanie.CIT,
        )
        for status, od, do in wiersze
    )


def _vat(conn: sqlite3.Connection) -> tuple[tuple[Okno, StatusVat], ...]:
    wiersze: list[tuple[str, str, str | None]] = conn.execute(
        'SELECT status, od, "do" FROM profil_vat ORDER BY od'
    ).fetchall()
    # Niezarejestrowany nie jest czynnym podatnikiem. Moduł vat czyta status z profil_vat dokładnie.
    return tuple(
        (_okno(od, do), StatusVat.CZYNNY if status == "czynny" else StatusVat.ZWOLNIONY)
        for status, od, do in wiersze
    )


def _wspolnicy(conn: sqlite3.Connection) -> tuple[Wspolnik, ...]:
    wiersze: list[tuple[int, str, int, int, str, str, str | None]] = conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" '
        "FROM wspolnik ORDER BY id"
    ).fetchall()
    return tuple(
        Wspolnik(
            id=str(wspolnik_id),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=_okno(od, do),
        )
        for wspolnik_id, nazwa, licznik, mianownik, forma, od, do in wiersze
    )


def _okresy(tabele: _Tabele) -> tuple[OkresCech, ...]:
    okna: list[Okno] = [
        *(okno for okno, _ in tabele.formy),
        *(okno for okno, _ in tabele.pit),
        *(okno for okno, _ in tabele.cit),
        *(okno for okno, _ in tabele.vat),
    ]
    granice = sorted(_granice(okna))
    okresy: list[OkresCech] = []
    for i, poczatek in enumerate(granice):
        koniec = dzien_przed(granice[i + 1]) if i + 1 < len(granice) else None
        cechy = _cechy_na(poczatek, tabele)
        if cechy is None:
            continue
        okno = Okno(poczatek, koniec)
        # Sąsiednie okresy o tych samych cechach to jeden okres.
        if okresy and okresy[-1].cechy == cechy and _przylega(okresy[-1].okno, okno):
            okresy[-1] = OkresCech(Okno(okresy[-1].okno.od, koniec), cechy)
        else:
            okresy.append(OkresCech(okno, cechy))
    return tuple(okresy)


def _przylega(wczesniej: Okno, pozniej: Okno) -> bool:
    return wczesniej.do is not None and dzien_po(wczesniej.do) == pozniej.od


def _granice(okna: Iterable[Okno]) -> set[date]:
    granice: set[date] = set()
    for okno in okna:
        granice.add(okno.od)
        if okno.do is not None:
            granice.add(dzien_po(okno.do))
    return granice


def _cechy_na(dzien: date, tabele: _Tabele) -> Cechy | None:
    formy = _wiersz_na(tabele.formy, dzien)
    vat = _wiersz_na(tabele.vat, dzien)
    if formy is None or vat is None:
        return None
    forma, ksiega = formy
    opodatkowanie: Opodatkowanie | None
    if forma is Forma.JDG:
        opodatkowanie = _wiersz_na(tabele.pit, dzien)
    elif forma is Forma.SPOLKA_ZOO:
        opodatkowanie = _wiersz_na(tabele.cit, dzien)
    else:
        # Spółka cywilna nie płaci podatku sama, opodatkowanie ma każdy wspólnik osobno.
        opodatkowanie = Opodatkowanie.U_WSPOLNIKOW
    if opodatkowanie is None:
        return None
    return Cechy(forma, ksiega, opodatkowanie, vat)


def _wiersz_na[T](wiersze: Sequence[tuple[Okno, T]], dzien: date) -> T | None:
    pasujace = [wartosc for okno, wartosc in wiersze if okno.zawiera(dzien)]
    if len(pasujace) > 1:
        # Okna jednej tabeli nie nakładają się, bo pilnuje tego baza. Dwa wiersze to błąd.
        raise ValueError(
            f"Na dzień {dzien.isoformat()} pasuje {len(pasujace)} wierszy tej samej tabeli."
        )
    return pasujace[0] if pasujace else None


def _okno(od: str, do: str | None) -> Okno:
    return Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do))
