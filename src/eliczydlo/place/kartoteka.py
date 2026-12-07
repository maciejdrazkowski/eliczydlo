"""Kartoteka płacowa: osoby zgłaszane przez płatnika i ich umowy.

Tabele z migracji 0073: `umowa_placowa`, `zakres_skladek_umowy` i
`stopa_wypadkowa_platnika`. Moduł zapisuje i czyta wiersze oraz trzyma
reguły, które muszą być prawdziwe niezależnie od drogi wejścia: kod tytułu
z rodzajem umowy, zakres składek z tytułem, rozłączność umów jednej osoby.
Odmowę z komunikatem wydaje `uslugi.place` przed pierwszym zapisem.

Odczyty zwracają wiersze po pozycji (bez zmiany `conn.row_factory`), bo
część wołających czyta to samo połączenie jako krotki.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.podatki.ubezpieczenie import maskuj_pesel
from eliczydlo.zus.kedu import pesel_ma_poprawna_cyfre_kontrolna

RODZAJE_UMOWY: tuple[str, ...] = ("umowa_o_prace", "umowa_zlecenia", "powolanie")
KUP_ZNANE: tuple[str, ...] = ("podstawowe", "podwyzszone", "procent20", "brak")
PPK_ZNANE: tuple[str, ...] = ("nie_uczestniczy", "uczestniczy")
PPK_OBSLUGIWANE: tuple[str, ...] = ("nie_uczestniczy",)
SKLADKI: tuple[str, ...] = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")

#: Kod tytułu każdego rodzaju odpłatnej umowy: postać kanoniczna, sześć cyfr,
#: sufiks `00` (bez prawa do emerytury i bez stopnia niepełnosprawności).
KOD_UMOWY_O_PRACE = "011000"
KOD_ZLECENIA = "041100"
KOD_POWOLANIA_Z_WYNAGRODZENIEM = "225000"

_KONIEC_SWIATA = "9999-12-31"
_OKRES = re.compile(r"[0-9]{4}-[0-9]{2}")
_STOPA = re.compile(r"[0-9]{1,2}(\.[0-9]{1,2})?")

_SQL_UMOWY = (
    "SELECT u.id, u.ubezpieczony_id, p.imie, p.nazwisko, p.pesel, u.rodzaj, "
    "u.obowiazuje_od, u.obowiazuje_do, u.wynagradzany, u.kod_tytulu, u.kup, "
    "u.pit2, u.ppk "
    "FROM umowa_placowa AS u JOIN ubezpieczony AS p ON p.id = u.ubezpieczony_id "
)
_SQL_KOLEJNOSC_UMOW = " ORDER BY p.nazwisko, p.imie, u.obowiazuje_od, u.id"


@dataclass(frozen=True)
class UmowaPlacowa:
    """Wiersz kartoteki bez pełnego PESEL-u: GUI i web dostają tylko
    `pesel_zamaskowany`."""

    id: int
    ubezpieczony_id: int
    imie: str
    nazwisko: str
    pesel_zamaskowany: str
    rodzaj: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    wynagradzany: bool
    kod_tytulu: str | None
    kup: str
    pit2: bool
    ppk: str
    zakres: tuple[str, ...]


@dataclass(frozen=True)
class StopaWypadkowa:
    """Stopa w procentach jako tekst (`'1.67'`): liczbę dziesiętną zamienia
    warstwa liczenia, nie kartoteka i nie ekran."""

    id: int
    obowiazuje_od: date
    obowiazuje_do: date | None
    stopa: str
    podstawa: str


def kod_tytulu_dla(rodzaj: str, *, wynagradzany: bool) -> str | None:
    """Kod tytułu, jaki niesie rodzaj umowy. `None` wyłącznie dla nieodpłatnego
    powołania: taka osoba nie podlega składkom u tego płatnika."""
    if rodzaj == "umowa_o_prace":
        return KOD_UMOWY_O_PRACE
    if rodzaj == "umowa_zlecenia":
        return KOD_ZLECENIA
    if rodzaj == "powolanie":
        return KOD_POWOLANIA_Z_WYNAGRODZENIEM if wynagradzany else None
    raise NieprawidloweDaneError(f"Rodzaj umowy „{rodzaj}” jest nieznany.", kod="place.rodzaj")


def zakres_skladek_dla(rodzaj: str, *, wynagradzany: bool, dobrowolne_chorobowe: bool) -> tuple[str, ...]:
    """Składki, od których płatnik liczy i zgłasza tę osobę.

    Pracownik podlega wszystkim pięciu (chorobowe jest obowiązkowe). Zleceniobiorca
    ma cztery obowiązkowe: emerytalne, rentowe, wypadkowe (art. 12 ust. 1 u.s.u.s.)
    i zdrowotne; chorobowe zależy od oświadczenia (art. 6 ust. 1 pkt 4 u.s.u.s.).
    Powołanie z wynagrodzeniem podlega tylko zdrowotnemu."""
    if rodzaj == "umowa_o_prace":
        return SKLADKI
    if rodzaj == "umowa_zlecenia":
        bazowy = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
        return (*bazowy, "chorobowe") if dobrowolne_chorobowe else bazowy
    if rodzaj == "powolanie" and wynagradzany:
        return ("zdrowotne",)
    return ()


def kup_dozwolone(rodzaj: str, *, wynagradzany: bool) -> tuple[str, ...]:
    """Koszty uzyskania przychodu, jakie wolno wpisać do umowy danego rodzaju."""
    if rodzaj == "umowa_o_prace":
        return ("podstawowe", "podwyzszone")
    if rodzaj == "umowa_zlecenia":
        return ("procent20", "brak")
    if wynagradzany:
        return ("podstawowe", "podwyzszone", "brak")
    return ("brak",)


def granice_miesiaca(okres: str) -> tuple[date, date]:
    """`'2026-11'` -> (2026-11-01, 2026-11-30)."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="place.okres")
    rok, miesiac = int(okres[:4]), int(okres[5:])
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(f"Okres {okres!r}: miesiąc spoza 01–12.", kod="place.okres")
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, 1), date(rok, miesiac, ostatni)


def sprawdz_pesel(pesel: str) -> str:
    """PESEL oczyszczony ze spacji i myślników, albo odmowa. Komunikat nie
    zawiera numeru: to dana osobowa, a komunikat idzie na stronę."""
    oczyszczony = pesel.replace(" ", "").replace("-", "")
    if len(oczyszczony) != 11 or not (oczyszczony.isascii() and oczyszczony.isdigit()):
        raise NieprawidloweDaneError("PESEL nie ma kształtu jedenastu cyfr.", kod="place.pesel")
    if not pesel_ma_poprawna_cyfre_kontrolna(oczyszczony):
        raise NieprawidloweDaneError("PESEL ma błędną cyfrę kontrolną.", kod="place.pesel")
    return oczyszczony


def normalizuj_stope(tekst: str) -> str:
    """`'1,67'` -> `'1.67'`. Odmowa dla wszystkiego, co nie jest procentem
    z najwyżej dwoma miejscami po przecinku i z zakresem (0, 10)."""
    kanoniczna = tekst.strip().replace(",", ".")
    if not _STOPA.fullmatch(kanoniczna) or not Decimal(0) < Decimal(kanoniczna) < Decimal(10):
        raise NieprawidloweDaneError(
            f"Stopa wypadkowa „{tekst}” nie jest procentem z zakresu 0–10 (np. 1,67).",
            kod="place.stopa",
        )
    return kanoniczna


def _zakres(conn: sqlite3.Connection, umowa_id: int) -> tuple[str, ...]:
    wiersze = conn.execute(
        "SELECT skladka FROM zakres_skladek_umowy WHERE umowa_placowa_id = ? ORDER BY skladka",
        (umowa_id,),
    ).fetchall()
    return tuple(w[0] for w in wiersze)


def _z_wiersza(conn: sqlite3.Connection, w: tuple) -> UmowaPlacowa:
    umowa_id = int(w[0])
    return UmowaPlacowa(
        id=umowa_id,
        ubezpieczony_id=int(w[1]),
        imie=w[2],
        nazwisko=w[3],
        pesel_zamaskowany=maskuj_pesel(w[4]),
        rodzaj=w[5],
        obowiazuje_od=date.fromisoformat(w[6]),
        obowiazuje_do=None if w[7] is None else date.fromisoformat(w[7]),
        wynagradzany=bool(w[8]),
        kod_tytulu=w[9],
        kup=w[10],
        pit2=bool(w[11]),
        ppk=w[12],
        zakres=_zakres(conn, umowa_id),
    )


def znajdz_osobe(conn: sqlite3.Connection, pesel: str) -> tuple[int, str, str, str] | None:
    """`(id, imie, nazwisko, rola)` osoby o tym PESEL-u albo `None`."""
    wiersz = conn.execute(
        "SELECT id, imie, nazwisko, rola FROM ubezpieczony WHERE pesel = ?", (pesel,)
    ).fetchone()
    return None if wiersz is None else (int(wiersz[0]), wiersz[1], wiersz[2], wiersz[3])


def umowy_osoby_nakladajace(
    conn: sqlite3.Connection, ubezpieczony_id: int, od: date, do: date | None
) -> list[tuple[int, str]]:
    """Umowy tej osoby, które nachodzą na przedział `[od, do]` (`do=None` = trwa).
    Zwraca `(id, rodzaj)`."""
    wiersze = conn.execute(
        "SELECT id, rodzaj FROM umowa_placowa "
        "WHERE ubezpieczony_id = ? AND ? <= COALESCE(obowiazuje_do, ?) "
        "AND COALESCE(?, ?) >= obowiazuje_od ORDER BY id",
        (
            ubezpieczony_id,
            od.isoformat(),
            _KONIEC_SWIATA,
            None if do is None else do.isoformat(),
            _KONIEC_SWIATA,
        ),
    ).fetchall()
    return [(int(w[0]), w[1]) for w in wiersze]


def pobierz_umowe(conn: sqlite3.Connection, umowa_id: int) -> UmowaPlacowa | None:
    w = conn.execute(_SQL_UMOWY + "WHERE u.id = ?", (umowa_id,)).fetchone()
    return None if w is None else _z_wiersza(conn, w)


def lista_umow(conn: sqlite3.Connection) -> list[UmowaPlacowa]:
    wiersze = conn.execute(_SQL_UMOWY + _SQL_KOLEJNOSC_UMOW.strip()).fetchall()
    return [_z_wiersza(conn, w) for w in wiersze]


def umowy_w_miesiacu(conn: sqlite3.Connection, okres: str) -> list[UmowaPlacowa]:
    """Umowy obejmujące cały miesiąc albo jego część, z datami brzegowymi
    włącznie (umowa od 16 listopada obejmuje listopad)."""
    pierwszy, ostatni = granice_miesiaca(okres)
    wiersze = conn.execute(
        _SQL_UMOWY
        + "WHERE u.obowiazuje_od <= ? AND COALESCE(u.obowiazuje_do, ?) >= ?"
        + _SQL_KOLEJNOSC_UMOW,
        (ostatni.isoformat(), _KONIEC_SWIATA, pierwszy.isoformat()),
    ).fetchall()
    return [_z_wiersza(conn, w) for w in wiersze]


def czy_platnik_skladek(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy w tym miesiącu płatnik ma kogoś do zgłoszenia w DRA.

    True, gdy umowa z kodem tytułu nachodzi na miesiąc. Nieodpłatne powołanie
    (bez kodu) nie liczy się. Właściciel JDG też się nie liczy: jego tytuł
    żyje w `okres_ubezpieczenia`, nie tutaj."""
    pierwszy, ostatni = granice_miesiaca(okres)
    wiersz = conn.execute(
        "SELECT 1 FROM umowa_placowa WHERE kod_tytulu IS NOT NULL "
        "AND obowiazuje_od <= ? AND COALESCE(obowiazuje_do, ?) >= ? LIMIT 1",
        (ostatni.isoformat(), _KONIEC_SWIATA, pierwszy.isoformat()),
    ).fetchone()
    return wiersz is not None


def wstaw_umowe(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    zakres: tuple[str, ...],
) -> int:
    """Zapisuje umowę i jej zakres składek. Wywołuje to wyłącznie `uslugi.place`
    w jednej transakcji z osobą i dziennikiem."""
    kursor = conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, "
        "obowiazuje_do, wynagradzany, kod_tytulu, kup, pit2, ppk) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ubezpieczony_id,
            rodzaj,
            od.isoformat(),
            None if do is None else do.isoformat(),
            int(wynagradzany),
            kod_tytulu,
            kup,
            int(pit2),
            ppk,
        ),
    )
    umowa_id = wymagany_lastrowid(kursor)
    conn.executemany(
        "INSERT INTO zakres_skladek_umowy (umowa_placowa_id, skladka) VALUES (?, ?)",
        [(umowa_id, skladka) for skladka in zakres],
    )
    return umowa_id


def zakoncz_umowe(conn: sqlite3.Connection, umowa_id: int, do: date) -> None:
    conn.execute(
        "UPDATE umowa_placowa SET obowiazuje_do = ? WHERE id = ?",
        (do.isoformat(), umowa_id),
    )


def wstaw_stope(
    conn: sqlite3.Connection, *, od: date, do: date | None, stopa: str, podstawa: str
) -> int:
    kursor = conn.execute(
        "INSERT INTO stopa_wypadkowa_platnika (obowiazuje_od, obowiazuje_do, stopa, podstawa) "
        "VALUES (?, ?, ?, ?)",
        (od.isoformat(), None if do is None else do.isoformat(), stopa, podstawa.strip()),
    )
    return wymagany_lastrowid(kursor)


def _z_wiersza_stopy(w: tuple) -> StopaWypadkowa:
    return StopaWypadkowa(
        id=int(w[0]),
        obowiazuje_od=date.fromisoformat(w[1]),
        obowiazuje_do=None if w[2] is None else date.fromisoformat(w[2]),
        stopa=w[3],
        podstawa=w[4],
    )


def stopa_na_dzien(conn: sqlite3.Connection, dzien: date) -> StopaWypadkowa | None:
    """Stopa obowiązująca w dniu `dzien`. Brak wiersza to `None`, a nie
    domyślna stopa: wołający odmawia i nie zgaduje."""
    w = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, stopa, podstawa "
        "FROM stopa_wypadkowa_platnika "
        "WHERE obowiazuje_od <= ? AND COALESCE(obowiazuje_do, ?) >= ? "
        "ORDER BY obowiazuje_od DESC LIMIT 1",
        (dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchone()
    return None if w is None else _z_wiersza_stopy(w)


def lista_stop(conn: sqlite3.Connection) -> list[StopaWypadkowa]:
    wiersze = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, stopa, podstawa "
        "FROM stopa_wypadkowa_platnika ORDER BY obowiazuje_od DESC, id DESC"
    ).fetchall()
    return [_z_wiersza_stopy(w) for w in wiersze]
