"""SQL tabel podatku u źródła: `cit_wyplata_zrodlo` (zapis z storniem) i `rezydencja_odbiorcy` (kartoteka).

Nic tu nie liczy i nie sprawdza reguł. Storno to wiersz z `koryguje_id`, a wypłata zostaje.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.cit.dane_zrodlo import RekordRezydencji, TytulWyplaty
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.okres import Okres

_TABELA_WYPLAT = "cit_wyplata_zrodlo"
_TABELA_REZYDENCJI = "rezydencja_odbiorcy"

# Wypłata pierwotna, której nie stornowano. Ten warunek jest w każdym zapytaniu o wypłaty, które się liczą.
sql_czynne = (
    "w.rodzaj_zapisu = 'pierwotny' AND NOT EXISTS "
    "(SELECT 1 FROM cit_wyplata_zrodlo s WHERE s.koryguje_id = w.id AND s.rodzaj_zapisu = 'storno')"
)

_KOLUMNY = (
    "w.id, w.kontrahent_id, w.tytul, w.dzien, w.kwota_gr, w.podatek_gr, "
    "EXISTS (SELECT 1 FROM cit_wyplata_zrodlo s WHERE s.koryguje_id = w.id AND s.rodzaj_zapisu = 'storno') AS cofnieta"
)


@dataclass(frozen=True, slots=True)
class WierszWyplaty:
    id: int
    kontrahent_id: int
    tytul: TytulWyplaty
    dzien: date
    kwota_gr: int
    podatek_gr: int
    cofnieta: bool


def _wiersz(w: tuple[object, ...]) -> WierszWyplaty:
    id_, kontrahent_id, tytul, dzien, kwota_gr, podatek_gr, cofnieta = w
    if not (
        isinstance(id_, int)
        and isinstance(kontrahent_id, int)
        and isinstance(tytul, str)
        and isinstance(dzien, str)
        and isinstance(kwota_gr, int)
        and isinstance(podatek_gr, int)
        and isinstance(cofnieta, int)
    ):
        raise ValueError("Wiersz wypłaty ma zły typ kolumny. To błąd programu.")
    return WierszWyplaty(
        id=id_,
        kontrahent_id=kontrahent_id,
        tytul=TytulWyplaty(tytul),
        dzien=date.fromisoformat(dzien),
        kwota_gr=kwota_gr,
        podatek_gr=podatek_gr,
        cofnieta=bool(cofnieta),
    )


def wczytaj(conn: sqlite3.Connection, wyplata_id: int) -> WierszWyplaty | None:
    """Wypłata pierwotna o tym numerze, także cofnięta. Wiersz storna nie jest wypłatą."""
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_wyplata_zrodlo AS w WHERE w.id = ? AND w.rodzaj_zapisu = 'pierwotny'",
        (wyplata_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def czynne(conn: sqlite3.Connection) -> tuple[WierszWyplaty, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_wyplata_zrodlo AS w WHERE {sql_czynne} ORDER BY w.dzien, w.id"
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def w_okresie(conn: sqlite3.Connection, okres: Okres) -> tuple[WierszWyplaty, ...]:
    """Wypłaty pierwotne z dniem w okresie, także cofnięte. Wiersze storna tu nie wchodzą."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_wyplata_zrodlo AS w WHERE w.rodzaj_zapisu = 'pierwotny' "
        "AND w.dzien BETWEEN ? AND ? ORDER BY w.dzien, w.id",
        (okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def najwczesniejsza_wyplata(conn: sqlite3.Connection) -> date | None:
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT MIN(dzien) FROM cit_wyplata_zrodlo WHERE rodzaj_zapisu = 'pierwotny'"
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return date.fromisoformat(wiersz[0])


def dodaj_wyplate(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA_WYPLAT, naglowek, teraz=teraz)


def stornuj_wyplate(conn: sqlite3.Connection, wyplata_id: int, powod: str, teraz: datetime) -> int:
    """Storno kopiuje wypłatę ze zmienionym znakiem kwot. Nagłówka storna nikt nie podaje."""
    return zapis.stornuj(conn, _TABELA_WYPLAT, wyplata_id, naglowek={}, powod=powod, teraz=teraz)


def rekord_rezydencji(
    conn: sqlite3.Connection, kolumna: str, podmiot_id: int, dzien: date
) -> RekordRezydencji | None:
    """Najnowszy certyfikat, którego `certyfikat_od` nie jest późniejsze niż dzień wypłaty.

    Wpis bez daty początku nie wchodzi: bez daty nie wiadomo, od kiedy certyfikat działa.
    """
    if kolumna not in ("kontrahent_id", "osoba_id"):
        raise ValueError("Nieznana kolumna rezydencji. To błąd programu.")
    wiersz: tuple[str, str | None, str | None, str | None] | None = conn.execute(
        f"SELECT kraj, certyfikat_od, certyfikat_do, zmiana_siedziby_od FROM rezydencja_odbiorcy "
        f"WHERE {kolumna} = ? AND certyfikat_od <= ? ORDER BY certyfikat_od DESC, id DESC LIMIT 1",
        (podmiot_id, dzien.isoformat()),
    ).fetchone()
    if wiersz is None:
        return None
    kraj, od, do, zmiana = wiersz
    return RekordRezydencji(
        kraj=kraj,
        certyfikat_od=None if od is None else date.fromisoformat(od),
        certyfikat_do=None if do is None else date.fromisoformat(do),
        zmiana_siedziby_od=None if zmiana is None else date.fromisoformat(zmiana),
    )


def dodaj_rezydencje(
    conn: sqlite3.Connection,
    kontrahent_id: int | None,
    osoba_id: int | None,
    kraj: str,
    certyfikat_od: date | None,
    certyfikat_do: date | None,
    zmiana_siedziby_od: date | None,
    teraz: datetime,
) -> int:
    naglowek: dict[str, int | str | None] = {
        "kontrahent_id": kontrahent_id,
        "osoba_id": osoba_id,
        "kraj": kraj,
        "certyfikat_od": None if certyfikat_od is None else certyfikat_od.isoformat(),
        "certyfikat_do": None if certyfikat_do is None else certyfikat_do.isoformat(),
        "zmiana_siedziby_od": None if zmiana_siedziby_od is None else zmiana_siedziby_od.isoformat(),
    }
    return zapis.dodaj_zapis(conn, _TABELA_REZYDENCJI, naglowek, teraz=teraz)
