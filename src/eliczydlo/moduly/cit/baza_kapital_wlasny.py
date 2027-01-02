"""SQL tabel kosztu dopłat i zatrzymanego zysku CIT: wkłady, ujęcia roku i zwroty. Nic tu nie liczy i nie sprawdza reguł."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_kapital_wlasny import RodzajKapitalu
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

_WKLAD = "cit_wklad_kapitalu"
_KOSZT = "cit_koszt_kapitalu"
_ZWROT = "cit_zwrot_doplaty"

# Cofnięty wpis zostaje w tabeli z `cofa_id`, więc czynny to ten, na który nikt nie wskazuje.
_CZYNNY_WKLAD = "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_wklad_kapitalu c WHERE c.cofa_id = w.id)"
_CZYNNY_KOSZT = "k.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_koszt_kapitalu c WHERE c.cofa_id = k.id)"
_CZYNNY_ZWROT = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_zwrot_doplaty c WHERE c.cofa_id = z.id)"

# Wiersz cofnięcia nie jest wkładem, a wkład cofnięty ma wiersz cofający, więc oba są nieczynne.
_NIECZYNNY_WKLAD = "(w.cofa_id IS NOT NULL OR EXISTS (SELECT 1 FROM cit_wklad_kapitalu c WHERE c.cofa_id = w.id))"


@dataclass(frozen=True, slots=True)
class WkladZapis:
    id: int
    rodzaj: RodzajKapitalu
    kwota: Decimal
    data_wplywu: date
    na_pokrycie_straty: bool
    bez_uzasadnienia: bool
    dekret_id: int | None
    nieczynny: bool


@dataclass(frozen=True, slots=True)
class KosztZapis:
    id: int
    rok: date
    roznica_id: int
    kwota: Decimal


_KOLUMNY_WKLAD = (
    "w.id, w.rodzaj, w.kwota_gr, w.data_wplywu, w.na_pokrycie_straty, w.bez_uzasadnienia, w.dekret_id, "
    f"{_NIECZYNNY_WKLAD} AS nieczynny"
)


def _wklad(w: tuple[object, ...]) -> WkladZapis:
    id_, rodzaj, kwota_gr, data_wplywu, pokrycie, bez_uzasadnienia, dekret_id, nieczynny = w
    if not isinstance(id_, int) or not isinstance(kwota_gr, int) or not isinstance(data_wplywu, str):
        raise ValueError("Wiersz cit_wklad_kapitalu ma kolumny innego typu. To błąd programu.")
    if not isinstance(rodzaj, str):
        raise ValueError("Wiersz cit_wklad_kapitalu ma rodzaj innego typu. To błąd programu.")
    return WkladZapis(
        id=id_,
        rodzaj=RodzajKapitalu(rodzaj),
        kwota=z_groszy(kwota_gr),
        data_wplywu=date.fromisoformat(data_wplywu),
        na_pokrycie_straty=pokrycie == 1,
        bez_uzasadnienia=bez_uzasadnienia == 1,
        dekret_id=dekret_id if isinstance(dekret_id, int) else None,
        nieczynny=bool(nieczynny),
    )


def _koszt(w: tuple[object, ...]) -> KosztZapis:
    id_, rok, roznica_id, kwota_gr = w
    if not isinstance(id_, int) or not isinstance(rok, str) or not isinstance(roznica_id, int):
        raise ValueError("Wiersz cit_koszt_kapitalu ma kolumny innego typu. To błąd programu.")
    if not isinstance(kwota_gr, int):
        raise ValueError("Wiersz cit_koszt_kapitalu ma kwotę innego typu. To błąd programu.")
    return KosztZapis(id=id_, rok=date.fromisoformat(rok), roznica_id=roznica_id, kwota=z_groszy(kwota_gr))


def wczytaj_wklad(conn: sqlite3.Connection, wklad_id: int) -> WkladZapis | None:
    wiersz = conn.execute(f"SELECT {_KOLUMNY_WKLAD} FROM cit_wklad_kapitalu AS w WHERE w.id = ?", (wklad_id,)).fetchone()
    return None if wiersz is None else _wklad(wiersz)


def czynne_wklady(conn: sqlite3.Connection) -> tuple[WkladZapis, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_WKLAD} FROM cit_wklad_kapitalu AS w WHERE {_CZYNNY_WKLAD} ORDER BY w.id",
    ).fetchall()
    return tuple(_wklad(wiersz) for wiersz in wiersze)


def koszty_czynne(conn: sqlite3.Connection) -> tuple[KosztZapis, ...]:
    wiersze = conn.execute(
        f"SELECT k.id, k.rok, k.roznica_id, k.kwota_gr FROM cit_koszt_kapitalu AS k WHERE {_CZYNNY_KOSZT} ORDER BY k.id",
    ).fetchall()
    return tuple(_koszt(wiersz) for wiersz in wiersze)


def koszt_roku(conn: sqlite3.Connection, rok: date) -> KosztZapis | None:
    wiersz = conn.execute(
        f"SELECT k.id, k.rok, k.roznica_id, k.kwota_gr FROM cit_koszt_kapitalu AS k "
        f"WHERE k.rok = ? AND {_CZYNNY_KOSZT}",
        (rok.isoformat(),),
    ).fetchone()
    return None if wiersz is None else _koszt(wiersz)


def zwrocone(conn: sqlite3.Connection, wklad_id: int) -> tuple[Decimal, ...]:
    wiersze = conn.execute(
        f"SELECT z.zwrocono_gr FROM cit_zwrot_doplaty AS z WHERE z.wklad_id = ? AND {_CZYNNY_ZWROT} ORDER BY z.id",
        (wklad_id,),
    ).fetchall()
    return tuple(z_groszy(kwota_gr) for (kwota_gr,) in wiersze if isinstance(kwota_gr, int))


def dodaj_wklad(
    conn: sqlite3.Connection,
    *,
    rodzaj: RodzajKapitalu,
    kwota: Decimal,
    data_wplywu: date,
    na_pokrycie_straty: bool,
    bez_uzasadnienia: bool,
    dekret_id: int | None,
    teraz: datetime,
) -> int:
    naglowek: dict[str, int | str | None] = {
        "rodzaj": rodzaj.value,
        "kwota_gr": na_grosze(kwota),
        "data_wplywu": data_wplywu.isoformat(),
        "na_pokrycie_straty": int(na_pokrycie_straty),
        "bez_uzasadnienia": int(bez_uzasadnienia),
        "dekret_id": dekret_id,
    }
    return zapis.dodaj_zapis(conn, _WKLAD, naglowek, teraz=teraz)


def cofnij_wklad(conn: sqlite3.Connection, wklad_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _WKLAD, wklad_id, powod=powod, teraz=teraz)


def dodaj_koszt(conn: sqlite3.Connection, *, rok: date, roznica_id: int, kwota: Decimal, teraz: datetime) -> int:
    naglowek: dict[str, int | str | None] = {
        "rok": rok.isoformat(),
        "roznica_id": roznica_id,
        "kwota_gr": na_grosze(kwota),
    }
    return zapis.dodaj_zapis(conn, _KOSZT, naglowek, teraz=teraz)


def cofnij_koszt(conn: sqlite3.Connection, koszt_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _KOSZT, koszt_id, powod=powod, teraz=teraz)


def dodaj_zwrot(
    conn: sqlite3.Connection,
    *,
    wklad_id: int,
    dzien_zwrotu: date,
    zwrocono: Decimal,
    przychod_roznica_id: int | None,
    teraz: datetime,
) -> int:
    naglowek: dict[str, int | str | None] = {
        "wklad_id": wklad_id,
        "dzien_zwrotu": dzien_zwrotu.isoformat(),
        "zwrocono_gr": na_grosze(zwrocono),
        "przychod_roznica_id": przychod_roznica_id,
    }
    return zapis.dodaj_zapis(conn, _ZWROT, naglowek, teraz=teraz)
