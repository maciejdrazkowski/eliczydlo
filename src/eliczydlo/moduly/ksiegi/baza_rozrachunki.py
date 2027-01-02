"""Tabele rozrachunków: odczyt zapisów, rozrachunków, rozliczeń i sald, zapis terminu i wycofania.

Reguł i odmów tu nie ma. Zapisy rozliczeń idą przez `silnik.baza.zapis` w transakcji, którą otwiera usługa.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_dekret import Strona
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak jak zwraca SELECT z `_ZAPIS`: zapis z dekretem, kontem i dniem storna dekretu.
type _ZapisSurowy = tuple[
    int, int, int, str, str, int, str | None, str | None, int, int | None, str, str, str, str, str | None,
]
# Wiersz tak jak zwraca SELECT z rozrachunku.
type _RozrachunekSurowy = tuple[int, int, int | None, str | None, int]
# Wiersz tak jak zwraca SELECT z rozliczeń.
type _RozliczenieSurowy = tuple[int, int, int, str, int, str | None, str, int | None]
# Wiersz tak jak zwraca SELECT z `_KOMPLET`.
type _KompletSurowy = tuple[
    int, int, int, int | None, str | None, str | None, int, str, str, int, str | None, str | None,
    str, str, str | None, str | None, str, int | None, str | None, int,
]

# Zapis z dekretem i jego storno. `stornowany_dzien` to dzień ujęcia storna, NULL = storna nie ma.
_ZAPIS = (
    "SELECT z.id, d.id, k.id, k.numer, z.strona, z.kwota_gr, z.waluta, z.kwota_wal, d.zatwierdzono IS NOT NULL, "
    "d.numer, d.opis, d.rodzaj_zapisu, d.data_operacji, d.data_ujecia, "
    "(SELECT MIN(s.data_ujecia) FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno') "
    "FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id JOIN konto AS k ON k.id = z.konto_id"
)

# Rozrachunek z zapisem, dekretem i kontrahentem. Ujęta kwota to suma Ma minus Wn na kontach wynikowych dekretu.
_KOMPLET = (
    "SELECT r.id, z.id, d.id, r.kontrahent_id, kt.nazwa, r.termin, k.id, k.numer, z.strona, z.kwota_gr, z.waluta, "
    "z.kwota_wal, d.data_ujecia, d.data_operacji, d.data_dowodu, d.numer_dowodu, d.zrodlo, d.dokument_id, "
    "(SELECT MIN(s.data_ujecia) FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno'), "
    "(SELECT COALESCE(SUM(CASE WHEN zz.strona = 'MA' THEN zz.kwota_gr ELSE -zz.kwota_gr END), 0) "
    "FROM zapis AS zz JOIN konto AS kk ON kk.id = zz.konto_id WHERE zz.dekret_id = d.id AND kk.rodzaj = 'WYNIKOWE') "
    "FROM rozrachunek AS r JOIN zapis AS z ON z.id = r.zapis_id JOIN dekret AS d ON d.id = z.dekret_id "
    "JOIN konto AS k ON k.id = z.konto_id LEFT JOIN kontrahent AS kt ON kt.id = r.kontrahent_id "
    "WHERE d.zatwierdzono IS NOT NULL AND d.data_ujecia <= ? "
    "ORDER BY k.numer, r.termin IS NULL, r.termin, r.id"
)

_ROZLICZENIE = (
    "SELECT id, rozrachunek_id, zapis_id, dzien, kwota_gr, kwota_wal, rodzaj_zapisu, koryguje_id "
    "FROM rozliczenie_rozrachunku"
)


@dataclass(frozen=True, slots=True)
class ZapisRozrachunkowy:
    id: int
    dekret_id: int
    konto_id: int
    konto_numer: str
    strona: Strona
    # Ujemna, gdy zapis jest stornem. Znak kwoty niesie wartość razem ze stroną.
    kwota_gr: int
    waluta: str | None
    kwota_wal: Decimal | None
    zatwierdzono: bool
    numer: int | None
    opis: str
    rodzaj_zapisu: str
    data_operacji: date
    data_ujecia: date
    stornowany_dzien: date | None


@dataclass(frozen=True, slots=True)
class RozrachunekRow:
    id: int
    zapis_id: int
    kontrahent_id: int | None
    termin: date | None
    wycofany: bool


@dataclass(frozen=True, slots=True)
class RozliczenieRow:
    id: int
    rozrachunek_id: int
    zapis_id: int
    dzien: date
    kwota_gr: int
    kwota_wal: Decimal | None
    rodzaj_zapisu: str
    koryguje_id: int | None


@dataclass(frozen=True, slots=True)
class KompletRow:
    id: int
    zapis_id: int
    dekret_id: int
    kontrahent_id: int | None
    kontrahent: str | None
    termin: date | None
    konto_id: int
    konto_numer: str
    strona: Strona
    kwota_gr: int
    waluta: str | None
    kwota_wal: Decimal | None
    data_ujecia: date
    data_operacji: date
    data_dowodu: date | None
    numer_dowodu: str | None
    zrodlo: str
    dokument_id: int | None
    stornowany_dzien: date | None
    ujeta_gr: int


def zapis(conn: sqlite3.Connection, zapis_id: int) -> ZapisRozrachunkowy | None:
    wiersz: _ZapisSurowy | None = conn.execute(f"{_ZAPIS} WHERE z.id = ?", (zapis_id,)).fetchone()
    return None if wiersz is None else _zapis(wiersz)


def zapisy_dekretu(conn: sqlite3.Connection, dekret_id: int) -> tuple[ZapisRozrachunkowy, ...]:
    wiersze: list[_ZapisSurowy] = conn.execute(
        f"{_ZAPIS} WHERE z.dekret_id = ? ORDER BY z.id", (dekret_id,)
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def zapisy_konta(conn: sqlite3.Connection, konto_id: int) -> tuple[ZapisRozrachunkowy, ...]:
    wiersze: list[_ZapisSurowy] = conn.execute(
        f"{_ZAPIS} WHERE z.konto_id = ? ORDER BY z.id", (konto_id,)
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def rozrachunek(conn: sqlite3.Connection, rozrachunek_id: int) -> RozrachunekRow | None:
    wiersz: _RozrachunekSurowy | None = conn.execute(
        "SELECT id, zapis_id, kontrahent_id, termin, wycofano IS NOT NULL FROM rozrachunek WHERE id = ?",
        (rozrachunek_id,),
    ).fetchone()
    return None if wiersz is None else _rozrachunek(wiersz)


def rozrachunek_dla_zapisu(conn: sqlite3.Connection, zapis_id: int) -> RozrachunekRow | None:
    wiersz: _RozrachunekSurowy | None = conn.execute(
        "SELECT id, zapis_id, kontrahent_id, termin, wycofano IS NOT NULL FROM rozrachunek WHERE zapis_id = ?",
        (zapis_id,),
    ).fetchone()
    return None if wiersz is None else _rozrachunek(wiersz)


def komplet(conn: sqlite3.Connection, dzien: date) -> tuple[KompletRow, ...]:
    # Rozrachunki z zapisem ujętym do dnia. Storno i rozliczenia filtruje usługa, bo każde ma swój dzień.
    wiersze: list[_KompletSurowy] = conn.execute(_KOMPLET, (dzien.isoformat(),)).fetchall()
    return tuple(_komplet(wiersz) for wiersz in wiersze)


def rozliczenia_wszystkie(conn: sqlite3.Connection) -> tuple[RozliczenieRow, ...]:
    wiersze: list[_RozliczenieSurowy] = conn.execute(f"{_ROZLICZENIE} ORDER BY id").fetchall()
    return tuple(_rozliczenie(wiersz) for wiersz in wiersze)


def rozliczenie(conn: sqlite3.Connection, rozliczenie_id: int) -> RozliczenieRow | None:
    wiersz: _RozliczenieSurowy | None = conn.execute(
        f"{_ROZLICZENIE} WHERE id = ?", (rozliczenie_id,)
    ).fetchone()
    return None if wiersz is None else _rozliczenie(wiersz)


def storno_rozliczenia(conn: sqlite3.Connection, rozliczenie_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM rozliczenie_rozrachunku WHERE koryguje_id = ? AND rodzaj_zapisu = 'storno'",
        (rozliczenie_id,),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def saldo_kont_do(conn: sqlite3.Connection, dzien: date) -> tuple[tuple[str, int], ...]:
    # Saldo w groszach: Wn minus Ma, bez dekretów roboczych. Storno z dniem po `dzien` jeszcze nie działa.
    wiersze: list[tuple[str, int]] = conn.execute(
        "SELECT k.numer, COALESCE(SUM(CASE WHEN z.strona = 'WN' THEN z.kwota_gr ELSE -z.kwota_gr END), 0) "
        "FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id JOIN konto AS k ON k.id = z.konto_id "
        "WHERE d.zatwierdzono IS NOT NULL AND d.data_ujecia <= ? GROUP BY k.numer",
        (dzien.isoformat(),),
    ).fetchall()
    return tuple((numer, int(gr)) for numer, gr in wiersze)


def ustaw_termin(conn: sqlite3.Connection, rozrachunek_id: int, termin: date) -> None:
    conn.execute("UPDATE rozrachunek SET termin = ? WHERE id = ?", (termin.isoformat(), rozrachunek_id))


def oznacz_wycofany(conn: sqlite3.Connection, rozrachunek_id: int, teraz: datetime) -> None:
    conn.execute(
        "UPDATE rozrachunek SET wycofano = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), rozrachunek_id),
    )


def _zapis(wiersz: _ZapisSurowy) -> ZapisRozrachunkowy:
    (
        id_, dekret_id, konto_id, numer_konta, strona, kwota_gr, waluta, kwota_wal, zatwierdzono,
        numer, opis, rodzaj, operacji, ujecia, storno,
    ) = wiersz
    return ZapisRozrachunkowy(
        id=id_,
        dekret_id=dekret_id,
        konto_id=konto_id,
        konto_numer=numer_konta,
        strona=Strona[strona],
        kwota_gr=kwota_gr,
        waluta=waluta,
        kwota_wal=None if kwota_wal is None else Decimal(kwota_wal),
        zatwierdzono=bool(zatwierdzono),
        numer=numer,
        opis=opis,
        rodzaj_zapisu=rodzaj,
        data_operacji=date.fromisoformat(operacji),
        data_ujecia=date.fromisoformat(ujecia),
        stornowany_dzien=None if storno is None else date.fromisoformat(storno),
    )


def _rozrachunek(wiersz: _RozrachunekSurowy) -> RozrachunekRow:
    id_, zapis_id, kontrahent_id, termin, wycofany = wiersz
    return RozrachunekRow(
        id=id_,
        zapis_id=zapis_id,
        kontrahent_id=kontrahent_id,
        termin=None if termin is None else date.fromisoformat(termin),
        wycofany=bool(wycofany),
    )


def _rozliczenie(wiersz: _RozliczenieSurowy) -> RozliczenieRow:
    id_, rozrachunek_id, zapis_id, dzien, kwota_gr, kwota_wal, rodzaj, koryguje = wiersz
    return RozliczenieRow(
        id=id_,
        rozrachunek_id=rozrachunek_id,
        zapis_id=zapis_id,
        dzien=date.fromisoformat(dzien),
        kwota_gr=kwota_gr,
        kwota_wal=None if kwota_wal is None else Decimal(kwota_wal),
        rodzaj_zapisu=rodzaj,
        koryguje_id=koryguje,
    )


def _komplet(wiersz: _KompletSurowy) -> KompletRow:
    (
        id_, zapis_id, dekret_id, kontrahent_id, kontrahent, termin, konto_id, numer_konta, strona, kwota_gr,
        waluta, kwota_wal, ujecia, operacji, dowodu, numer_dowodu, zrodlo, dokument_id, storno, ujeta_gr,
    ) = wiersz
    return KompletRow(
        id=id_,
        zapis_id=zapis_id,
        dekret_id=dekret_id,
        kontrahent_id=kontrahent_id,
        kontrahent=kontrahent,
        termin=None if termin is None else date.fromisoformat(termin),
        konto_id=konto_id,
        konto_numer=numer_konta,
        strona=Strona[strona],
        kwota_gr=kwota_gr,
        waluta=waluta,
        kwota_wal=None if kwota_wal is None else Decimal(kwota_wal),
        data_ujecia=date.fromisoformat(ujecia),
        data_operacji=date.fromisoformat(operacji),
        data_dowodu=None if dowodu is None else date.fromisoformat(dowodu),
        numer_dowodu=numer_dowodu,
        zrodlo=zrodlo,
        dokument_id=dokument_id,
        stornowany_dzien=None if storno is None else date.fromisoformat(storno),
        ujeta_gr=ujeta_gr,
    )
