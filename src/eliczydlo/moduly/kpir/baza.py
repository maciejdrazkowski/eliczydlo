"""SQL wpisów KPiR: odczyt wpisów i kwot, numeracja roku i wskazanie tabeli zapisu.

Zapis idzie przez `silnik.baza.zapis`, a ten moduł tylko wskazuje tabele i czyta wiersze. Reguł i odmów tu nie ma,
a zapis zakłada otwartą transakcję. Wpis czynny to zatwierdzony wpis, którego nie odwrócił storno. Tak samo liczy
wyzwalacz `klucz_czynny`, więc odczyt i baza nie mogą się rozjechać.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from eliczydlo.moduly.kpir.dane_wpis import OznaczenieWpisu, RodzajDowodu, RodzajZapisu, ZrodloWpisu
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_czynne, sql_do_wydruku

TABELA = "kpir_wpis"
TABELA_KWOT = "kpir_wpis_kwota"

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[
    int, int, int | None, str, str, str, int | None, str | None, str | None, str | None, str | None,
    str | None, int | None, str | None, str | None, str | None, int, str, str, int | None, int, int | None,
    int | None,
]

_KOLUMNY = (
    "w.id, w.rok, w.lp, w.data_ujecia, w.opis, w.rodzaj_zapisu, w.koryguje_id, w.numer_ksef, w.numer_dowodu, "
    "w.kontrahent_identyfikator, w.kontrahent_nazwa, w.kontrahent_adres, w.w_tym_natura_gr, w.opis_br, w.uwagi, "
    "w.oznaczenie, w.kasowa, w.rodzaj_dowodu, w.zrodlo, w.zrodlo_id, w.czesc, w.faktura_zakupu_id, "
    "w.faktura_sprzedazy_id"
)
# Storno odwraca wpis, więc wpis jest czynny, gdy jest zatwierdzony, nie jest stornem i nic go nie odwraca.
_CZYNNY = (
    "w.zatwierdzono IS NOT NULL AND w.rodzaj_zapisu <> 'storno' "
    "AND NOT EXISTS (SELECT 1 FROM kpir_wpis AS c WHERE c.koryguje_id = w.id AND c.rodzaj_zapisu = 'storno')"
)


@dataclass(frozen=True, slots=True)
class WierszWpisu:
    id: int
    rok: int
    # NULL tylko w roboczym, bo numer nadaje zatwierdzenie.
    lp: int | None
    data_ujecia: date
    opis: str
    rodzaj_zapisu: RodzajZapisu
    koryguje_id: int | None
    numer_ksef: str | None
    numer_dowodu: str | None
    kontrahent_identyfikator: str | None
    kontrahent_nazwa: str | None
    kontrahent_adres: str | None
    w_tym_natura_gr: int | None
    opis_br: str | None
    uwagi: str | None
    # NULL = wpis przeniesiony, użytkownik jeszcze nie wskazał rodzaju.
    oznaczenie: OznaczenieWpisu | None
    kasowa: bool
    rodzaj_dowodu: RodzajDowodu
    zrodlo: ZrodloWpisu
    zrodlo_id: int | None
    czesc: int
    faktura_zakupu_id: int | None
    faktura_sprzedazy_id: int | None


def _wiersz(surowy: _Surowy) -> WierszWpisu:
    (
        id_, rok, lp, data_ujecia, opis, rodzaj_zapisu, koryguje_id, numer_ksef, numer_dowodu,
        kontrahent_identyfikator, kontrahent_nazwa, kontrahent_adres, w_tym_natura_gr, opis_br, uwagi,
        oznaczenie, kasowa, rodzaj_dowodu, zrodlo, zrodlo_id, czesc, faktura_zakupu_id, faktura_sprzedazy_id,
    ) = surowy
    return WierszWpisu(
        id=id_,
        rok=rok,
        lp=lp,
        data_ujecia=date.fromisoformat(data_ujecia),
        opis=opis,
        rodzaj_zapisu=RodzajZapisu(rodzaj_zapisu),
        koryguje_id=koryguje_id,
        numer_ksef=numer_ksef,
        numer_dowodu=numer_dowodu,
        kontrahent_identyfikator=kontrahent_identyfikator,
        kontrahent_nazwa=kontrahent_nazwa,
        kontrahent_adres=kontrahent_adres,
        w_tym_natura_gr=w_tym_natura_gr,
        opis_br=opis_br,
        uwagi=uwagi,
        oznaczenie=None if oznaczenie is None else OznaczenieWpisu(oznaczenie),
        kasowa=kasowa == 1,
        rodzaj_dowodu=RodzajDowodu(rodzaj_dowodu),
        zrodlo=ZrodloWpisu(zrodlo),
        zrodlo_id=zrodlo_id,
        czesc=czesc,
        faktura_zakupu_id=faktura_zakupu_id,
        faktura_sprzedazy_id=faktura_sprzedazy_id,
    )


def wczytaj(conn: sqlite3.Connection, wpis_id: int) -> WierszWpisu | None:
    """Wpis o tym numerze, czynny albo nie."""
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA} AS w WHERE w.id = ?", (wpis_id,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def czynny(conn: sqlite3.Connection, wpis_id: int) -> WierszWpisu | None:
    """Wpis o tym numerze, jeżeli jest czynny. Stornowany wpis i storno zwracają None."""
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA} AS w WHERE w.id = ? AND {_CZYNNY}", (wpis_id,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def kwoty(conn: sqlite3.Connection, wpis_id: int) -> tuple[tuple[str, int], ...]:
    """Kolumny wpisu z kwotą w groszach, w kolejności zapisu."""
    wiersze = conn.execute(
        f"SELECT kolumna, kwota_gr FROM {TABELA_KWOT} WHERE wpis_id = ? ORDER BY id", (wpis_id,)
    ).fetchall()
    return tuple((str(kolumna), int(kwota_gr)) for kolumna, kwota_gr in wiersze)


def nastepny_lp(conn: sqlite3.Connection, rok: int) -> int:
    """Kolejny numer w księdze roku. Storno też dostaje własny numer, więc liczy się każdy wiersz."""
    wiersz: tuple[int] = conn.execute(
        f"SELECT COALESCE(MAX(lp), 0) + 1 FROM {TABELA} WHERE rok = ?", (rok,)
    ).fetchone()
    return wiersz[0]


def czynny_lp_zrodla(
    conn: sqlite3.Connection, zrodlo: str, zrodlo_id: int, faktura_zakupu_id: int | None, czesc: int
) -> int | None:
    """Numer pozycji czynnego wpisu o tym kluczu źródła, albo None. Klucz jak w wyzwalaczu `klucz_czynny`."""
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT w.lp FROM {TABELA} AS w WHERE w.zrodlo = ? AND w.zrodlo_id = ? "
        f"AND w.faktura_zakupu_id IS ? AND w.czesc = ? AND {_CZYNNY} LIMIT 1",
        (zrodlo, zrodlo_id, faktura_zakupu_id, czesc),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def wpis_zrodla(conn: sqlite3.Connection, zrodlo: str, zrodlo_id: int) -> tuple[int, str, int] | None:
    """Czynny wpis pierwszej części tego źródła: numer, data ujęcia i suma kwot w groszach."""
    wiersz: tuple[int, str, int] | None = conn.execute(
        f"SELECT w.id, w.data_ujecia, "
        f"(SELECT COALESCE(SUM(k.kwota_gr), 0) FROM {TABELA_KWOT} AS k WHERE k.wpis_id = w.id) "
        f"FROM {TABELA} AS w WHERE w.zrodlo = ? AND w.zrodlo_id = ? AND w.czesc = 1 AND {_CZYNNY}",
        (zrodlo, zrodlo_id),
    ).fetchone()
    return wiersz


def dodaj(
    conn: sqlite3.Connection,
    naglowek: dict[str, SqlWartosc],
    kwoty_wpisu: list[dict[str, SqlWartosc]],
    teraz: datetime,
) -> int:
    """Wstawia wpis z jego kwotami. Wymaga otwartej transakcji, jak każdy zapis silnika."""
    return zapis.dodaj_zapis(conn, TABELA, naglowek, {TABELA_KWOT: kwoty_wpisu}, teraz=teraz)


def stornuj(
    conn: sqlite3.Connection,
    wpis_id: int,
    naglowek: dict[str, SqlWartosc],
    powod: str,
    teraz: datetime,
) -> int:
    """Wstawia storno wpisu. Kwoty zmieniają znak, a `naglowek` podaje numer i dopinane pola oryginału."""
    return zapis.stornuj(conn, TABELA, wpis_id, naglowek=naglowek, powod=powod, teraz=teraz)


def dopnij(conn: sqlite3.Connection, wpis_id: int, wartosci: dict[str, SqlWartosc]) -> None:
    """Dopina kolumny, które były puste. Drugą zmianę odrzuca baza."""
    zapis.dopnij(conn, TABELA, wpis_id, wartosci)


# `ekran` to zatwierdzone wpisy razem ze stornami, bo storno i wpis zerują się w sumie. `wydruk` bez par z tego samego
# miesiąca. `czynne` bez wpisów, które storno odwróciło, i bez samych storn.
Zrodlo = Literal["ekran", "wydruk", "czynne"]


def _sql_zrodla(zrodlo: Zrodlo) -> str:
    if zrodlo == "ekran":
        return sql_czynne(TABELA)
    if zrodlo == "wydruk":
        return sql_do_wydruku(TABELA)
    return f"(SELECT * FROM {TABELA} AS w WHERE {_CZYNNY})"


def wpisy(conn: sqlite3.Connection, zrodlo: Zrodlo, od: date, do: date) -> tuple[WierszWpisu, ...]:
    """Wpisy z dniem ujęcia w okresie, rosnąco po roku i numerze księgi."""
    surowe: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM {_sql_zrodla(zrodlo)} AS w "
        "WHERE w.data_ujecia BETWEEN ? AND ? ORDER BY w.rok, w.lp",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(_wiersz(surowy) for surowy in surowe)


def kwoty_okresu(conn: sqlite3.Connection, zrodlo: Zrodlo, od: date, do: date) -> tuple[tuple[int, str, int], ...]:
    """Kwoty wpisów z dniem ujęcia w okresie: numer wpisu, kolumna i kwota w groszach, w kolejności zapisu."""
    wiersze: list[tuple[int, str, int]] = conn.execute(
        f"SELECT k.wpis_id, k.kolumna, k.kwota_gr FROM {TABELA_KWOT} AS k "
        f"JOIN {_sql_zrodla(zrodlo)} AS w ON w.id = k.wpis_id "
        "WHERE w.data_ujecia BETWEEN ? AND ? ORDER BY k.wpis_id, k.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple((int(wpis_id), str(kolumna), int(kwota_gr)) for wpis_id, kolumna, kwota_gr in wiersze)
