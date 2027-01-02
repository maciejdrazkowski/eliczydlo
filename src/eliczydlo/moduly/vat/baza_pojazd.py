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


@dataclass(frozen=True, slots=True)
class ZmianaPojazdu:
    # Zmiana przeznaczenia z ewidencji. Czynna to taka, której nie cofnięto i która sama nie jest cofnięciem.
    id: int
    pojazd_id: int
    faktura_zakupu_id: int
    data_zmiany: date
    prawo: PrawoOdliczenia
    proporcja: Decimal
    podstawa: PodstawaPelnego
    data_vat26: date | None
    czynna: bool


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
    # Pierwsza przyjęta wysyłka produkcyjnego JPK_V7M albo JPK_V7K za miesiąc. Próba testowa nie liczy się jako przesłanie.
    rekord: tuple[str | None] = conn.execute(
        """SELECT MIN(date(w.wyslano)) FROM wysylka AS w JOIN deklaracja AS d ON d.id = w.deklaracja_id
           WHERE w.kanal = 'JPK' AND w.srodowisko = 'prod' AND w.wynik = 'przyjete'
             AND d.rodzaj IN ('JPK_V7M', 'JPK_V7K') AND d.od = ? AND d."do" = ?""",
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


def _zmiana(rekord: tuple[int, int, int, str, str, str, str, str | None, int]) -> ZmianaPojazdu:
    id_, pojazd_id, faktura_id, dzien, prawo, proporcja, podstawa, vat26, czynna = rekord
    return ZmianaPojazdu(
        id=id_,
        pojazd_id=pojazd_id,
        faktura_zakupu_id=faktura_id,
        data_zmiany=date.fromisoformat(dzien),
        prawo=PrawoOdliczenia[prawo.upper()],
        proporcja=Decimal(proporcja),
        podstawa=_podstawa(podstawa),
        data_vat26=None if vat26 is None else date.fromisoformat(vat26),
        czynna=bool(czynna),
    )


_ZMIANA_SELECT = (
    "SELECT z.id, pf.pojazd_id, z.faktura_zakupu_id, z.data_zmiany, z.prawo_do_odliczenia, z.proporcja, "
    "z.podstawa_pelnego, z.data_vat26, "
    "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia c WHERE c.cofa_id = z.id) "
    "FROM vat_zmiana_przeznaczenia AS z JOIN vat_pojazd_faktura AS pf ON pf.faktura_zakupu_id = z.faktura_zakupu_id"
)


def zmiana(conn: sqlite3.Connection, zmiana_id: int) -> ZmianaPojazdu | None:
    rekord: tuple[int, int, int, str, str, str, str, str | None, int] | None = conn.execute(
        f"{_ZMIANA_SELECT} WHERE z.id = ?", (zmiana_id,)
    ).fetchone()
    return None if rekord is None else _zmiana(rekord)


def prawo_zmiany(conn: sqlite3.Connection, pojazd_id: int, dzien: date | None) -> PrawoOdliczenia | None:
    # Stan pojazdu to ostatnia czynna zmiana z dnia albo wcześniejsza. Bez dnia liczy się ostatnia ze wszystkich.
    rekord: tuple[str] | None = conn.execute(
        """SELECT z.prawo_do_odliczenia FROM vat_zmiana_przeznaczenia AS z
           JOIN vat_pojazd_faktura AS pf ON pf.faktura_zakupu_id = z.faktura_zakupu_id
           WHERE pf.pojazd_id = ? AND z.cofa_id IS NULL
             AND NOT EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia c WHERE c.cofa_id = z.id)
             AND (? IS NULL OR z.data_zmiany <= ?)
           ORDER BY z.data_zmiany DESC, z.id DESC LIMIT 1""",
        (pojazd_id, _data(dzien), _data(dzien)),
    ).fetchone()
    return None if rekord is None else PrawoOdliczenia[rekord[0].upper()]


def czy_ostatnia_czynna(conn: sqlite3.Connection, zmiana_pojazdu: ZmianaPojazdu) -> bool:
    # Cofa się tylko ostatnią czynną zmianę, bo późniejsza zmiana liczy się od udziału po wcześniejszej.
    rekord: tuple[int] | None = conn.execute(
        """SELECT 1 FROM vat_zmiana_przeznaczenia AS z
           JOIN vat_pojazd_faktura AS pf ON pf.faktura_zakupu_id = z.faktura_zakupu_id
           WHERE pf.pojazd_id = ? AND z.cofa_id IS NULL
             AND NOT EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia c WHERE c.cofa_id = z.id)
             AND (z.data_zmiany > ? OR (z.data_zmiany = ? AND z.id > ?)) LIMIT 1""",
        (
            zmiana_pojazdu.pojazd_id,
            zmiana_pojazdu.data_zmiany.isoformat(),
            zmiana_pojazdu.data_zmiany.isoformat(),
            zmiana_pojazdu.id,
        ),
    ).fetchone()
    return rekord is None


def czynne_zmiany_w_miesiacu(conn: sqlite3.Connection, zmiana_pojazdu: ZmianaPojazdu) -> int:
    rekord: tuple[int] = conn.execute(
        """SELECT COUNT(*) FROM vat_zmiana_przeznaczenia AS z
           WHERE z.faktura_zakupu_id = ? AND substr(z.data_zmiany, 1, 7) = ?
             AND z.cofa_id IS NULL
             AND NOT EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia c WHERE c.cofa_id = z.id)""",
        (zmiana_pojazdu.faktura_zakupu_id, zmiana_pojazdu.data_zmiany.isoformat()[:7]),
    ).fetchone()
    return rekord[0]


def korekty_zmiany(conn: sqlite3.Connection, zmiana_pojazdu: ZmianaPojazdu, dowod: str) -> tuple[int, ...]:
    # Korekta zmiany to czynny wpis z tym dowodem i miesiącem zmiany. Bez kwoty korekty wpisu nie ma.
    rekordy: list[tuple[int]] = conn.execute(
        f"""SELECT w.id FROM {sql_czynne("vat_wpis")} AS w
            WHERE w.rodzaj = 'korekta_naliczonego' AND w.faktura_zakupu_id = ? AND w.okres = ? AND w.dowod = ?
              AND w.rodzaj_zapisu <> 'storno'
              AND NOT EXISTS (SELECT 1 FROM vat_wpis c WHERE c.koryguje_id = w.id AND c.rodzaj_zapisu = 'storno')
            ORDER BY w.id""",
        (zmiana_pojazdu.faktura_zakupu_id, zmiana_pojazdu.data_zmiany.isoformat()[:7], dowod),
    ).fetchall()
    return tuple(rekord[0] for rekord in rekordy)


def zapisz_cofniecie(conn: sqlite3.Connection, zmiana_pojazdu: ZmianaPojazdu, powod: str, teraz: datetime) -> int:
    # Cofnięcie to osobny wiersz z `cofa_id`, a zmiana zostaje. Pola kopiuje się z cofniętej zmiany.
    kursor = conn.execute(
        "INSERT INTO vat_zmiana_przeznaczenia "
        "(faktura_zakupu_id, data_zmiany, prawo_do_odliczenia, proporcja, podstawa_pelnego, data_vat26, "
        "cofa_id, powod_cofniecia, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            zmiana_pojazdu.faktura_zakupu_id,
            zmiana_pojazdu.data_zmiany.isoformat(),
            zmiana_pojazdu.prawo.name.lower(),
            _tekst(zmiana_pojazdu.proporcja),
            zmiana_pojazdu.podstawa.name.lower(),
            _data(zmiana_pojazdu.data_vat26),
            zmiana_pojazdu.id,
            powod,
            teraz.isoformat(),
        ),
    )
    return int(kursor.lastrowid or 0)


def wycofaj(conn: sqlite3.Connection, pojazd_id: int, teraz: datetime) -> bool:
    # Wycofany pojazd zostaje w ewidencji, a jego numer zwalnia się dla nowego wiersza.
    kursor = conn.execute(
        "UPDATE vat_pojazd SET wycofano = ? WHERE id = ? AND wycofano IS NULL", (teraz.isoformat(), pojazd_id)
    )
    return kursor.rowcount == 1
