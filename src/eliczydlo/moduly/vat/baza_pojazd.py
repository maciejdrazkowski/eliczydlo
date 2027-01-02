"""SQL pojazdów VAT: kartoteka pojazdu, zakup pojazdu z ewidencji, termin przesłania JPK i zapis zmiany przeznaczenia.

Bez reguł i bez dziennika. Zapisy idą w transakcji wołającego.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.vat.dane_pojazd import PodstawaPelnego, ZapiszPojazd
from eliczydlo.moduly.vat.dane_wpis import PrawoOdliczenia
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class PojazdWiersz:
    id: int
    nr_rejestracyjny: str | None
    nazwa: str
    prywatny: bool
    podstawa: PodstawaPelnego
    pierwszy_wydatek: date | None
    data_vat26: date | None


@dataclass(frozen=True, slots=True)
class ZakupPojazdu:
    # Czynny wpis zakupu, z którego liczy się korekta: podatek, udział i proporcja odliczenia.
    faktura_zakupu_id: int
    okres: Okres
    podatek: Decimal
    udzial: Decimal
    proporcja: Decimal | None


def _data(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _tekst(wartosc: Decimal | None) -> str | None:
    # Tak jak ewidencja VAT: ten sam zapis dla 0.5 i 0.50.
    return None if wartosc is None else format(wartosc.normalize(), "f")


def _podstawa(tekst: str) -> PodstawaPelnego:
    return PodstawaPelnego[tekst.upper()]


def _wiersz(wiersz: tuple[int, str | None, str, int, str, str | None, str | None]) -> PojazdWiersz:
    id_, nr, nazwa, prywatny, podstawa, pierwszy, vat26 = wiersz
    return PojazdWiersz(
        id=id_,
        nr_rejestracyjny=nr,
        nazwa=nazwa,
        prywatny=bool(prywatny),
        podstawa=_podstawa(podstawa),
        pierwszy_wydatek=None if pierwszy is None else date.fromisoformat(pierwszy),
        data_vat26=None if vat26 is None else date.fromisoformat(vat26),
    )


_KOLUMNY_POJAZDU = "id, nr_rejestracyjny, nazwa, prywatny, podstawa_pelnego, pierwszy_wydatek, data_vat26"


def wstaw(conn: sqlite3.Connection, z: ZapiszPojazd, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO vat_pojazd (nr_rejestracyjny, nazwa, prywatny, podstawa_pelnego, pierwszy_wydatek, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            z.nr_rejestracyjny,
            z.nazwa,
            int(z.prywatny),
            z.podstawa.name.lower(),
            _data(z.pierwszy_wydatek),
            teraz.isoformat(),
        ),
    )
    return int(kursor.lastrowid or 0)


def wiersz(conn: sqlite3.Connection, pojazd_id: int) -> PojazdWiersz | None:
    # Pojazd wycofany też się odczytuje: jego zakup i korekty zostają w ewidencji.
    rekord: tuple[int, str | None, str, int, str, str | None, str | None] | None = conn.execute(
        f"SELECT {_KOLUMNY_POJAZDU} FROM vat_pojazd WHERE id = ?", (pojazd_id,)
    ).fetchone()
    return None if rekord is None else _wiersz(rekord)


def czynne(conn: sqlite3.Connection) -> tuple[PojazdWiersz, ...]:
    rekordy: list[tuple[int, str | None, str, int, str, str | None, str | None]] = conn.execute(
        f"SELECT {_KOLUMNY_POJAZDU} FROM vat_pojazd WHERE wycofano IS NULL ORDER BY id"
    ).fetchall()
    return tuple(_wiersz(rekord) for rekord in rekordy)


def numer_zajety(conn: sqlite3.Connection, nr_rejestracyjny: str) -> bool:
    rekord: tuple[int] | None = conn.execute(
        "SELECT 1 FROM vat_pojazd WHERE nr_rejestracyjny = ? AND wycofano IS NULL LIMIT 1", (nr_rejestracyjny,)
    ).fetchone()
    return rekord is not None


def ustaw_vat26(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> None:
    conn.execute("UPDATE vat_pojazd SET data_vat26 = ? WHERE id = ?", (dzien.isoformat(), pojazd_id))


def zakup(conn: sqlite3.Connection, pojazd_id: int) -> ZakupPojazdu | None:
    # Zakup pojazdu to czynny wpis zakupu z wierszem `nabycie`. Bez podatku albo udziału nie ma czego korygować.
    rekord: tuple[int, str, int, str, str | None] | None = conn.execute(
        f"""SELECT w.faktura_zakupu_id, w.okres, w.podatek_dokumentu_gr, w.udzial_pojazdu, w.proporcja
            FROM vat_pojazd_faktura AS pf
            JOIN {sql_czynne("vat_wpis")} AS w ON w.faktura_zakupu_id = pf.faktura_zakupu_id
            WHERE pf.pojazd_id = ? AND pf.rodzaj_wiersza = 'nabycie'
              AND w.rodzaj = 'zakup' AND w.rodzaj_zapisu <> 'storno'
              AND w.podatek_dokumentu_gr IS NOT NULL AND w.udzial_pojazdu IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM vat_wpis c WHERE c.koryguje_id = w.id AND c.rodzaj_zapisu = 'storno')
            ORDER BY w.id LIMIT 1""",
        (pojazd_id,),
    ).fetchone()
    if rekord is None:
        return None
    faktura_id, okres, podatek_gr, udzial, proporcja = rekord
    rok, miesiac = int(okres[:4]), int(okres[5:])
    return ZakupPojazdu(
        faktura_zakupu_id=faktura_id,
        okres=Okres.miesiac(rok, miesiac),
        podatek=z_groszy(podatek_gr),
        udzial=Decimal(udzial),
        proporcja=None if proporcja is None else Decimal(proporcja),
    )


def przeslanie_jpk(conn: sqlite3.Connection, okres: Okres) -> date | None:
    # Pierwsza przyjęta wysyłka produkcyjnego JPK_V7M za miesiąc. Próba testowa nie liczy się jako przesłanie.
    rekord: tuple[str | None] = conn.execute(
        """SELECT MIN(date(w.wyslano)) FROM wysylka AS w JOIN deklaracja AS d ON d.id = w.deklaracja_id
           WHERE w.kanal = 'JPK' AND w.srodowisko = 'prod' AND w.wynik = 'przyjete'
             AND d.rodzaj = 'JPK_V7M' AND d.od = ? AND d."do" = ?""",
        (okres.od.isoformat(), okres.do.isoformat()),
    ).fetchone()
    return None if rekord[0] is None else date.fromisoformat(rekord[0])


def zapisz_zmiane(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    dzien: date,
    prawo: PrawoOdliczenia,
    proporcja: Decimal,
    podstawa: PodstawaPelnego,
    data_vat26: date | None,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO vat_zmiana_przeznaczenia "
        "(faktura_zakupu_id, data_zmiany, prawo_do_odliczenia, proporcja, podstawa_pelnego, data_vat26, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            faktura_zakupu_id,
            dzien.isoformat(),
            prawo.name.lower(),
            _tekst(proporcja),
            podstawa.name.lower(),
            _data(data_vat26),
            teraz.isoformat(),
        ),
    )
    return int(kursor.lastrowid or 0)
