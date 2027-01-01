"""SQL wersji propozycji miesiąca. Zapis idzie tylko przez te funkcje, a odczyt oddaje to, co zapisano."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.doradca.dane_wersja import (
    KwotaWersji,
    PozycjaWersji,
    PowodWersji,
    PrzyjetaPozycja,
    ZapisanaPozycja,
    ZapisanaWersja,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.propozycja import GrupaPozycji, ParaPozycji

# Wiersze SELECT w kolejności kolumn z zapytań tego modułu.
type _Naglowek = tuple[int, int, str, str, int]
type _SurowaPozycja = tuple[
    str, str, str, str, str | None, int, int, int, str, str | None, int | None, int | None, str | None
]
type _SurowaKwota = tuple[str, str, int | None, str | None]
type _SurowaPrzyjeta = tuple[int, str, str, str, str | None, str]

# Nagłówek wersji; warunek WHERE dopisuje każde zapytanie.
_NAGLOWEK = (
    "SELECT w.id, w.numer, w.skrot, w.powod, "
    "EXISTS (SELECT 1 FROM doradca_przyjecie pr WHERE pr.wersja_id = w.id) "
    "FROM doradca_wersja w"
)


def ostatnia(conn: sqlite3.Connection, miesiac: Okres) -> ZapisanaWersja | None:
    # Ostatnia wersja to ta o najwyższym numerze w miesiącu.
    naglowek: _Naglowek | None = conn.execute(
        _NAGLOWEK + " WHERE w.miesiac = ? ORDER BY w.numer DESC LIMIT 1",
        (_tekst(miesiac),),
    ).fetchone()
    return None if naglowek is None else _wczytaj(conn, miesiac, naglowek)


def wersja(conn: sqlite3.Connection, miesiac: Okres, numer: int) -> ZapisanaWersja | None:
    naglowek: _Naglowek | None = conn.execute(
        _NAGLOWEK + " WHERE w.miesiac = ? AND w.numer = ?",
        (_tekst(miesiac), numer),
    ).fetchone()
    return None if naglowek is None else _wczytaj(conn, miesiac, naglowek)


def przyjete(conn: sqlite3.Connection, miesiac: Okres) -> tuple[PrzyjetaPozycja, ...]:
    # Pozycja przyjęta w kilku wersjach daje jeden wiersz, z najnowszą wersją. Wiersze tej wersji
    # idą w kolejności zapisu.
    wiersze: list[_SurowaPrzyjeta] = conn.execute(
        "SELECT w.numer, p.zrodlo, p.pozycja, p.nazwa, p.kod, pr.utworzono "
        "FROM doradca_wersja_pozycja p "
        "JOIN doradca_wersja w ON w.id = p.wersja_id "
        "JOIN doradca_przyjecie pr ON pr.wersja_id = w.id "
        "WHERE w.miesiac = ? AND p.odlozona = 0 AND (p.grupa = 'gotowe' OR p.zgoda = 1) "
        "ORDER BY w.numer DESC, p.id",
        (_tekst(miesiac),),
    ).fetchall()
    widziane: set[tuple[str, str]] = set()
    wynik: list[PrzyjetaPozycja] = []
    for numer, zrodlo, pozycja, nazwa, kod, utworzono in wiersze:
        if (zrodlo, pozycja) in widziane:
            continue
        widziane.add((zrodlo, pozycja))
        # Zgoda i grupa GOTOWE wymagają kodu, więc brak kodu to błąd zapisu, nie pusta wartość.
        if kod is None:
            raise ValueError(f"Przyjęta pozycja {zrodlo} {pozycja} nie ma kodu.")
        wynik.append(
            PrzyjetaPozycja(
                para=ParaPozycji(zrodlo=zrodlo, id=pozycja),
                nazwa=nazwa,
                kod=kod,
                numer=numer,
                przyjeto=datetime.fromisoformat(utworzono),
            )
        )
    return tuple(wynik)


def zapisz_wersje(
    conn: sqlite3.Connection,
    miesiac: Okres,
    numer: int,
    skrot: str,
    powod: PowodWersji,
    powrot_do_id: int | None,
    pozycje: tuple[PozycjaWersji, ...],
    kwoty: tuple[KwotaWersji, ...],
    *,
    teraz: datetime,
) -> int:
    utworzono = chwila_utc(teraz)
    kursor = conn.execute(
        "INSERT INTO doradca_wersja (miesiac, numer, skrot, powod, powrot_do_id, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (_tekst(miesiac), numer, skrot, powod.value, powrot_do_id, utworzono),
    )
    wersja_id = int(kursor.lastrowid or 0)
    for poz in pozycje:
        skutek = poz.skutek
        conn.execute(
            "INSERT INTO doradca_wersja_pozycja (wersja_id, zrodlo, pozycja, nazwa, grupa, kod, "
            "wybral_czlowiek, odlozona, zgoda, skrot_danych, notatka, koszt_gr, vat_gr, opis_skutku, utworzono) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                wersja_id,
                poz.pozycja.zrodlo,
                poz.pozycja.id,
                poz.pozycja.nazwa,
                poz.pozycja.grupa.value,
                poz.kod,
                int(poz.wybral_czlowiek),
                int(poz.odlozona),
                int(poz.zgoda),
                poz.pozycja.skrot_danych,
                poz.notatka or None,
                None if skutek is None or skutek.koszt is None else na_grosze(skutek.koszt),
                None
                if skutek is None or skutek.vat_odliczony is None
                else na_grosze(skutek.vat_odliczony),
                None if skutek is None else skutek.opis,
                utworzono,
            ),
        )
    for kwota in kwoty:
        conn.execute(
            "INSERT INTO doradca_wersja_kwota (wersja_id, klucz, nazwa, kwota_gr, powod, utworzono) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                wersja_id,
                kwota.klucz,
                kwota.nazwa,
                None if kwota.kwota is None else na_grosze(kwota.kwota),
                kwota.powod or None,
                utworzono,
            ),
        )
    return wersja_id


def zapisz_przyjecie(conn: sqlite3.Connection, wersja_id: int, pozycji: int, *, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO doradca_przyjecie (wersja_id, pozycji, utworzono) VALUES (?, ?, ?)",
        (wersja_id, pozycji, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def _wczytaj(conn: sqlite3.Connection, miesiac: Okres, naglowek: _Naglowek) -> ZapisanaWersja:
    wersja_id, numer, skrot, powod, przyjeta = naglowek
    pozycje: list[_SurowaPozycja] = conn.execute(
        "SELECT zrodlo, pozycja, nazwa, grupa, kod, wybral_czlowiek, odlozona, zgoda, "
        "skrot_danych, notatka, koszt_gr, vat_gr, opis_skutku "
        "FROM doradca_wersja_pozycja WHERE wersja_id = ? ORDER BY id",
        (wersja_id,),
    ).fetchall()
    kwoty: list[_SurowaKwota] = conn.execute(
        "SELECT klucz, nazwa, kwota_gr, powod FROM doradca_wersja_kwota WHERE wersja_id = ? ORDER BY id",
        (wersja_id,),
    ).fetchall()
    return ZapisanaWersja(
        id=wersja_id,
        miesiac=miesiac,
        numer=numer,
        skrot=skrot,
        powod=PowodWersji(powod),
        pozycje=tuple(_pozycja(w) for w in pozycje),
        kwoty=tuple(_kwota(w) for w in kwoty),
        przyjeta=bool(przyjeta),
    )


def _pozycja(wiersz: _SurowaPozycja) -> ZapisanaPozycja:
    zrodlo, pozycja, nazwa, grupa, kod, wybral, odlozona, zgoda, skrot, notatka, koszt_gr, vat_gr, opis = wiersz
    return ZapisanaPozycja(
        zrodlo=zrodlo,
        pozycja=pozycja,
        nazwa=nazwa,
        grupa=GrupaPozycji(grupa),
        kod=kod,
        wybral_czlowiek=bool(wybral),
        odlozona=bool(odlozona),
        zgoda=bool(zgoda),
        skrot_danych=skrot,
        notatka=notatka or "",
        koszt=None if koszt_gr is None else z_groszy(koszt_gr),
        vat=None if vat_gr is None else z_groszy(vat_gr),
        opis_skutku=opis or "",
    )


def _kwota(wiersz: _SurowaKwota) -> KwotaWersji:
    klucz, nazwa, kwota_gr, powod = wiersz
    return KwotaWersji(
        klucz=klucz,
        nazwa=nazwa,
        kwota=None if kwota_gr is None else z_groszy(kwota_gr),
        powod=powod or "",
    )


def _tekst(okres: Okres) -> str:
    """Miesiąc w postaci RRRR-MM. Okres, który nie jest całym miesiącem, to błąd programu."""
    if okres != Okres.miesiac(okres.od.year, okres.od.month):
        raise ValueError(f"Wersja dotyczy całego miesiąca, podano od {okres.od} do {okres.do}.")
    return f"{okres.od.year:04d}-{okres.od.month:02d}"
