"""SQL modułu PIT dla inwestycji zwolnionych: kartoteka decyzji, kwoty miesięczne, pomoc i utrata. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.pit.dane_inwestycje import KwotyMiesiaca, PodstawaZwolnienia, RodzajPomocy
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Czynny wiersz decyzji to taki, którego nie cofa żaden wiersz z `cofa_id`.
_CZYNNY_DECYZJA = "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM {tabela} c WHERE c.cofa_id = w.id)"


@dataclass(frozen=True, slots=True)
class Inwestycja:
    id: int
    podstawa: PodstawaZwolnienia
    numer: str
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    rodzaj_pomocy: RodzajPomocy
    dzien_startu_pomocy: date | None
    max_pomoc: Decimal


@dataclass(frozen=True, slots=True)
class WierszKwoty:
    id: int
    miesiac: str
    dane: KwotyMiesiaca


_KOLUMNY_INWESTYCJI = (
    "id, podstawa, numer, dzien_wszczecia, dzien_wydania, dzien_konca, rodzaj_pomocy, dzien_startu_pomocy, max_pomoc_gr"
)


def _inwestycja(wiersz: tuple[int, str, str, str, str, str, str, str | None, int]) -> Inwestycja:
    (id_, podstawa, numer, wszczecie, wydanie, koniec, rodzaj, start, max_gr) = wiersz
    return Inwestycja(
        id=id_,
        podstawa=PodstawaZwolnienia[podstawa.upper()],
        numer=numer,
        dzien_wszczecia=date.fromisoformat(wszczecie),
        dzien_wydania=date.fromisoformat(wydanie),
        dzien_konca=date.fromisoformat(koniec),
        rodzaj_pomocy=RodzajPomocy[rodzaj.upper()],
        dzien_startu_pomocy=None if start is None else date.fromisoformat(start),
        max_pomoc=z_groszy(max_gr),
    )


def wczytaj_inwestycje(conn: sqlite3.Connection, inwestycja_id: int) -> Inwestycja | None:
    wiersz: tuple[int, str, str, str, str, str, str, str | None, int] | None = conn.execute(
        f"SELECT {_KOLUMNY_INWESTYCJI} FROM inwestycja_zwolniona WHERE id = ?", (inwestycja_id,)
    ).fetchone()
    return None if wiersz is None else _inwestycja(wiersz)


def czynne_inwestycje(conn: sqlite3.Connection) -> tuple[Inwestycja, ...]:
    wiersze: list[tuple[int, str, str, str, str, str, str, str | None, int]] = conn.execute(
        f"SELECT {_KOLUMNY_INWESTYCJI} FROM inwestycja_zwolniona WHERE wycofano IS NULL ORDER BY dzien_wydania, id"
    ).fetchall()
    return tuple(_inwestycja(wiersz) for wiersz in wiersze)


def dodaj_inwestycje(
    conn: sqlite3.Connection,
    *,
    podstawa: PodstawaZwolnienia,
    numer: str,
    dzien_wszczecia: date,
    dzien_wydania: date,
    dzien_konca: date,
    rodzaj_pomocy: RodzajPomocy,
    dzien_startu_pomocy: date | None,
    max_pomoc: Decimal,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO inwestycja_zwolniona (podstawa, numer, dzien_wszczecia, dzien_wydania, dzien_konca, "
        "rodzaj_pomocy, dzien_startu_pomocy, max_pomoc_gr, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            podstawa.name.lower(),
            numer,
            dzien_wszczecia.isoformat(),
            dzien_wydania.isoformat(),
            dzien_konca.isoformat(),
            rodzaj_pomocy.name.lower(),
            None if dzien_startu_pomocy is None else dzien_startu_pomocy.isoformat(),
            na_grosze(max_pomoc),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def zmien_inwestycje(
    conn: sqlite3.Connection,
    inwestycja_id: int,
    *,
    numer: str,
    dzien_wszczecia: date,
    dzien_wydania: date,
    dzien_konca: date,
    dzien_startu_pomocy: date | None,
    max_pomoc: Decimal,
) -> None:
    conn.execute(
        "UPDATE inwestycja_zwolniona SET numer = ?, dzien_wszczecia = ?, dzien_wydania = ?, dzien_konca = ?, "
        "dzien_startu_pomocy = ?, max_pomoc_gr = ? WHERE id = ?",
        (
            numer,
            dzien_wszczecia.isoformat(),
            dzien_wydania.isoformat(),
            dzien_konca.isoformat(),
            None if dzien_startu_pomocy is None else dzien_startu_pomocy.isoformat(),
            na_grosze(max_pomoc),
            inwestycja_id,
        ),
    )


def wycofaj_inwestycje(conn: sqlite3.Connection, inwestycja_id: int, teraz: datetime) -> None:
    conn.execute(
        "UPDATE inwestycja_zwolniona SET wycofano = ? WHERE id = ?",
        (chwila_utc(teraz), inwestycja_id),
    )


def kwoty_czynne(conn: sqlite3.Connection, inwestycja_id: int) -> tuple[WierszKwoty, ...]:
    wiersze: list[tuple[int, str, int, int, int, int, int]] = conn.execute(
        "SELECT w.id, w.miesiac, w.w_tym_przychod_gr, w.w_tym_koszty_gr, w.w_tym_podatek_zwolniony_gr, "
        "w.na_terenie_z_decyzji, w.obejscie_prawa FROM inwestycja_kwota w "
        f"WHERE w.inwestycja_id = ? AND {_CZYNNY_DECYZJA.format(tabela='inwestycja_kwota')} ORDER BY w.miesiac",
        (inwestycja_id,),
    ).fetchall()
    return tuple(
        WierszKwoty(
            id=id_,
            miesiac=miesiac,
            dane=KwotyMiesiaca(
                przychod=z_groszy(przychod),
                koszty=z_groszy(koszty),
                podatek_zwolniony=z_groszy(podatek),
                na_terenie_z_decyzji=bool(na_terenie),
                obejscie_prawa=bool(obejscie),
            ),
        )
        for id_, miesiac, przychod, koszty, podatek, na_terenie, obejscie in wiersze
    )


def kwota_czynna(conn: sqlite3.Connection, kwota_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM inwestycja_kwota w WHERE w.id = ? AND {_CZYNNY_DECYZJA.format(tabela='inwestycja_kwota')}",
        (kwota_id,),
    ).fetchone()
    return wiersz is not None


def dodaj_kwote(
    conn: sqlite3.Connection,
    inwestycja_id: int,
    miesiac: str,
    dane: KwotyMiesiaca,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO inwestycja_kwota (inwestycja_id, miesiac, w_tym_przychod_gr, w_tym_koszty_gr, "
        "w_tym_podatek_zwolniony_gr, na_terenie_z_decyzji, obejscie_prawa, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            inwestycja_id,
            miesiac,
            na_grosze(dane.przychod),
            na_grosze(dane.koszty),
            na_grosze(dane.podatek_zwolniony),
            int(dane.na_terenie_z_decyzji),
            int(dane.obejscie_prawa),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def cofnij_kwote(conn: sqlite3.Connection, kwota_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza kwoty cofanego, żeby wydruk i ślad nie zależały od starszego wiersza.
    kursor = conn.execute(
        "INSERT INTO inwestycja_kwota (inwestycja_id, miesiac, w_tym_przychod_gr, w_tym_koszty_gr, "
        "w_tym_podatek_zwolniony_gr, na_terenie_z_decyzji, obejscie_prawa, cofa_id, powod_cofniecia, utworzono) "
        "SELECT inwestycja_id, miesiac, w_tym_przychod_gr, w_tym_koszty_gr, w_tym_podatek_zwolniony_gr, "
        "na_terenie_z_decyzji, obejscie_prawa, id, ?, ? FROM inwestycja_kwota WHERE id = ?",
        (powod, chwila_utc(teraz), kwota_id),
    )
    return int(kursor.lastrowid or 0)


def pomoc_czynna(conn: sqlite3.Connection, inwestycja_id: int, rok: int) -> Decimal | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT w.pozostalo_na_poczatek_gr FROM inwestycja_pomoc w "
        f"WHERE w.inwestycja_id = ? AND w.rok = ? AND {_CZYNNY_DECYZJA.format(tabela='inwestycja_pomoc')}",
        (inwestycja_id, rok),
    ).fetchone()
    return None if wiersz is None else z_groszy(wiersz[0])


def pomoc_czynna_id(conn: sqlite3.Connection, pomoc_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM inwestycja_pomoc w WHERE w.id = ? AND {_CZYNNY_DECYZJA.format(tabela='inwestycja_pomoc')}",
        (pomoc_id,),
    ).fetchone()
    return wiersz is not None


def dodaj_pomoc(conn: sqlite3.Connection, inwestycja_id: int, rok: int, pozostalo: Decimal, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO inwestycja_pomoc (inwestycja_id, rok, pozostalo_na_poczatek_gr, utworzono) VALUES (?, ?, ?, ?)",
        (inwestycja_id, rok, na_grosze(pozostalo), chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def cofnij_pomoc(conn: sqlite3.Connection, pomoc_id: int, powod: str, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO inwestycja_pomoc (inwestycja_id, rok, pozostalo_na_poczatek_gr, cofa_id, powod_cofniecia, utworzono) "
        "SELECT inwestycja_id, rok, pozostalo_na_poczatek_gr, id, ?, ? FROM inwestycja_pomoc WHERE id = ?",
        (powod, chwila_utc(teraz), pomoc_id),
    )
    return int(kursor.lastrowid or 0)


def dzien_utraty(conn: sqlite3.Connection, inwestycja_id: int) -> date | None:
    # Najwcześniejsza czynna utrata tej inwestycji, bez względu na osobę.
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT MIN(w.dzien_utraty) FROM inwestycja_utrata w "
        f"WHERE w.inwestycja_id = ? AND {_CZYNNY_DECYZJA.format(tabela='inwestycja_utrata')}",
        (inwestycja_id,),
    ).fetchone()
    return None if wiersz is None or wiersz[0] is None else date.fromisoformat(wiersz[0])


# Wpis odliczenia, cofnięcie i zapisany wiersz się nie zmieniają: zmiana to nowy wiersz z `cofa_id`.
# Czynny wpis to taki, którego nie cofa żaden wiersz z `cofa_id`, a sam wiersz cofnięcia nie jest czynny.
sql_czynne = "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zeznanie_odliczenie c WHERE c.cofa_id = w.id)"

_KOLUMNY_ODLICZEN = (
    "id, rok, osoba_id, rodzaj, data, kwota_gr, litry, rodzaj_darowizny, obdarowany, identyfikator_obdarowanego, "
    "kraj, obdarowany_wylaczony, w_kosztach, rok_pierwszego, rodzaj_rehabilitacji, dofinansowanie_gr, orzeczenie, "
    "dochod_osoby_w_limicie, cofa_id, powod_cofniecia"
)

_WierszOdliczen = tuple[
    int,
    int,
    int | None,
    str,
    str | None,
    int | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    int | None,
    int | None,
    int | None,
    str | None,
    int | None,
    int | None,
    int | None,
    int | None,
    str | None,
]


@dataclass(frozen=True, slots=True)
class WpisOdliczenia:
    id: int
    rok: int
    osoba_id: int | None
    rodzaj: str
    data: date | None
    kwota_gr: int | None
    # Litry krwi jako liczba dziesiętna zapisana tekstem.
    litry: str | None
    rodzaj_darowizny: str | None
    obdarowany: str | None
    identyfikator_obdarowanego: str | None
    kraj: str | None
    obdarowany_wylaczony: bool | None
    w_kosztach: bool | None
    rok_pierwszego: int | None
    rodzaj_rehabilitacji: str | None
    dofinansowanie_gr: int | None
    orzeczenie: bool | None
    dochod_osoby_w_limicie: bool | None
    cofa_id: int | None
    powod_cofniecia: str | None


def _bool(wartosc: int | None) -> bool | None:
    # NULL zostaje brakiem odpowiedzi, a nie „nie”.
    return None if wartosc is None else bool(wartosc)


def _wpis(wiersz: _WierszOdliczen) -> WpisOdliczenia:
    (
        id_,
        rok,
        osoba_id,
        rodzaj,
        data,
        kwota_gr,
        litry,
        rodzaj_darowizny,
        obdarowany,
        identyfikator,
        kraj,
        obdarowany_wylaczony,
        w_kosztach,
        rok_pierwszego,
        rodzaj_rehabilitacji,
        dofinansowanie_gr,
        orzeczenie,
        dochod_osoby_w_limicie,
        cofa_id,
        powod_cofniecia,
    ) = wiersz
    return WpisOdliczenia(
        id=id_,
        rok=rok,
        osoba_id=osoba_id,
        rodzaj=rodzaj,
        data=None if data is None else date.fromisoformat(data),
        kwota_gr=kwota_gr,
        litry=litry,
        rodzaj_darowizny=rodzaj_darowizny,
        obdarowany=obdarowany,
        identyfikator_obdarowanego=identyfikator,
        kraj=kraj,
        obdarowany_wylaczony=_bool(obdarowany_wylaczony),
        w_kosztach=_bool(w_kosztach),
        rok_pierwszego=rok_pierwszego,
        rodzaj_rehabilitacji=rodzaj_rehabilitacji,
        dofinansowanie_gr=dofinansowanie_gr,
        orzeczenie=_bool(orzeczenie),
        dochod_osoby_w_limicie=_bool(dochod_osoby_w_limicie),
        cofa_id=cofa_id,
        powod_cofniecia=powod_cofniecia,
    )


def wiersze_roku(conn: sqlite3.Connection, rok: int, osoba_id: int | None) -> tuple[WpisOdliczenia, ...]:
    # `IS` porównuje też NULL, więc właściciel JDG (osoba_id NULL) dostaje swoje wpisy.
    wiersze: list[_WierszOdliczen] = conn.execute(
        f"SELECT {_KOLUMNY_ODLICZEN} FROM zeznanie_odliczenie w "
        f"WHERE w.rok = ? AND w.osoba_id IS ? AND {sql_czynne} ORDER BY w.id",
        (rok, osoba_id),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def czynny_wpis(conn: sqlite3.Connection, wpis_id: int) -> WpisOdliczenia | None:
    wiersz: _WierszOdliczen | None = conn.execute(
        f"SELECT {_KOLUMNY_ODLICZEN} FROM zeznanie_odliczenie w WHERE w.id = ? AND {sql_czynne}",
        (wpis_id,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def wczytaj_wpis(conn: sqlite3.Connection, wpis_id: int) -> WpisOdliczenia | None:
    # Także cofnięcie i cofnięty wpis, bo ślad w dzienniku pokazuje każdy wiersz.
    wiersz: _WierszOdliczen | None = conn.execute(
        f"SELECT {_KOLUMNY_ODLICZEN} FROM zeznanie_odliczenie w WHERE w.id = ?",
        (wpis_id,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def wstaw_wpis(conn: sqlite3.Connection, kolumny: Mapping[str, SqlWartosc], teraz: datetime) -> int:
    # Nazwy kolumn idą z kodu, nigdy z danych użytkownika, więc składanie zapytania jest bezpieczne.
    nazwy = (*kolumny, "utworzono")
    znaki = ", ".join("?" for _ in nazwy)
    kursor = conn.execute(
        f"INSERT INTO zeznanie_odliczenie ({', '.join(nazwy)}) VALUES ({znaki})",
        (*kolumny.values(), chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def cofnij_wpis(conn: sqlite3.Connection, wpis_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza wpis, żeby każdy CHECK i ślad nie zależały od wiersza, który już nie jest czynny.
    kursor = conn.execute(
        "INSERT INTO zeznanie_odliczenie (rok, osoba_id, rodzaj, data, kwota_gr, litry, rodzaj_darowizny, "
        "obdarowany, identyfikator_obdarowanego, kraj, obdarowany_wylaczony, w_kosztach, rok_pierwszego, "
        "rodzaj_rehabilitacji, dofinansowanie_gr, orzeczenie, dochod_osoby_w_limicie, cofa_id, powod_cofniecia, "
        "utworzono) SELECT rok, osoba_id, rodzaj, data, kwota_gr, litry, rodzaj_darowizny, obdarowany, "
        "identyfikator_obdarowanego, kraj, obdarowany_wylaczony, w_kosztach, rok_pierwszego, rodzaj_rehabilitacji, "
        "dofinansowanie_gr, orzeczenie, dochod_osoby_w_limicie, id, ?, ? FROM zeznanie_odliczenie WHERE id = ?",
        (powod, chwila_utc(teraz), wpis_id),
    )
    return int(kursor.lastrowid or 0)


# Czynny wiersz ulgi to taki, którego nie cofa żaden wiersz z `cofa_id`. Sam wiersz cofnięcia nie jest czynny.
def _czynny_wiersz(alias: str, tabela: str) -> str:
    return f"{alias}.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM {tabela} c WHERE c.cofa_id = {alias}.id)"


@dataclass(frozen=True, slots=True)
class KwotaUlgi:
    id: int
    ulga: str
    rok_powstania: int
    rok_liczenia: int
    osoba_id: int | None
    kwota_gr: int
    dodatkowa_gr: int


@dataclass(frozen=True, slots=True)
class OdliczenieUlgi:
    id: int
    ulga_kwota_id: int
    rok: int
    miesiac: str | None
    sposob: str
    kwota_gr: int
    obliczenie_id: int | None


@dataclass(frozen=True, slots=True)
class WierszResztyUlgi:
    id: int
    rok_powstania: int
    rok_liczenia: int
    kwota_gr: int
    dodatkowa_gr: int
    wykorzystano_gr: int


_KOLUMNY_KWOTY_ULGI = "id, ulga, rok_powstania, rok_liczenia, osoba_id, kwota_gr, dodatkowa_gr"
_KOLUMNY_ODLICZENIA_ULGI = "id, ulga_kwota_id, rok, miesiac, sposob, kwota_gr, obliczenie_id"


def wczytaj_kwote_ulgi(conn: sqlite3.Connection, kwota_id: int) -> KwotaUlgi | None:
    wiersz: tuple[int, str, int, int, int | None, int, int] | None = conn.execute(
        f"SELECT {_KOLUMNY_KWOTY_ULGI} FROM ulga_kwota WHERE id = ?", (kwota_id,)
    ).fetchone()
    return None if wiersz is None else KwotaUlgi(*wiersz)


def kwota_ulgi_czynna(conn: sqlite3.Connection, kwota_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM ulga_kwota w WHERE w.id = ? AND {_czynny_wiersz('w', 'ulga_kwota')}", (kwota_id,)
    ).fetchone()
    return wiersz is not None


def wczytaj_odliczenie_ulgi(conn: sqlite3.Connection, odliczenie_id: int) -> OdliczenieUlgi | None:
    wiersz: tuple[int, int, int, str | None, str, int, int | None] | None = conn.execute(
        f"SELECT {_KOLUMNY_ODLICZENIA_ULGI} FROM ulga_odliczenie WHERE id = ?", (odliczenie_id,)
    ).fetchone()
    return None if wiersz is None else OdliczenieUlgi(*wiersz)


def odliczenie_ulgi_czynne(conn: sqlite3.Connection, odliczenie_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM ulga_odliczenie w WHERE w.id = ? AND {_czynny_wiersz('w', 'ulga_odliczenie')}",
        (odliczenie_id,),
    ).fetchone()
    return wiersz is not None


def suma_odliczen_ulgi_gr(conn: sqlite3.Connection, kwota_id: int) -> int:
    # Suma czynnych odliczeń wszystkich lat i sposobów z jednej kwoty, w groszach.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(w.kwota_gr), 0) FROM ulga_odliczenie w WHERE w.ulga_kwota_id = ? "
        f"AND {_czynny_wiersz('w', 'ulga_odliczenie')}",
        (kwota_id,),
    ).fetchone()
    return int(wiersz[0])


def czynne_odliczenia_ulgi_roku(conn: sqlite3.Connection, kwota_id: int, rok: int) -> tuple[int, ...]:
    # Odliczenia kwoty z jednego roku, w kolejności zapisu. Wpis sprzed programu ma ich najwyżej jedno.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT w.id FROM ulga_odliczenie w WHERE w.ulga_kwota_id = ? AND w.rok = ? "
        f"AND {_czynny_wiersz('w', 'ulga_odliczenie')} ORDER BY w.id",
        (kwota_id, rok),
    ).fetchall()
    return tuple(int(wiersz[0]) for wiersz in wiersze)


def czynne_reszty_ulgi(conn: sqlite3.Connection, ulga: str, rok: int, osoba_id: int | None) -> tuple[WierszResztyUlgi, ...]:
    # Własne odliczenie roku się nie liczy, a pomniejszenia zaliczek z tego roku już tak (art. 26e ust. 8 zd. 3).
    wiersze: list[tuple[int, int, int, int, int, int]] = conn.execute(
        "SELECT w.id, w.rok_powstania, w.rok_liczenia, w.kwota_gr, w.dodatkowa_gr, "
        "(SELECT COALESCE(SUM(o.kwota_gr), 0) FROM ulga_odliczenie o WHERE o.ulga_kwota_id = w.id "
        f"AND {_czynny_wiersz('o', 'ulga_odliczenie')} "
        "AND (o.sposob = 'pomniejszenie_zaliczek' OR (o.sposob IN ('odliczenie', 'zwrot') AND o.rok <> ?))) "
        "FROM ulga_kwota w WHERE w.ulga = ? AND w.rok_powstania < ? AND w.osoba_id IS ? "
        f"AND {_czynny_wiersz('w', 'ulga_kwota')} ORDER BY w.rok_powstania, w.id",
        (rok, ulga, rok, osoba_id),
    ).fetchall()
    return tuple(
        WierszResztyUlgi(
            id=id_,
            rok_powstania=rok_powstania,
            rok_liczenia=rok_liczenia,
            kwota_gr=kwota_gr,
            dodatkowa_gr=dodatkowa_gr,
            wykorzystano_gr=wykorzystano_gr,
        )
        for id_, rok_powstania, rok_liczenia, kwota_gr, dodatkowa_gr, wykorzystano_gr in wiersze
    )


def dodaj_kwote_ulgi(
    conn: sqlite3.Connection,
    *,
    ulga: str,
    rok_powstania: int,
    rok_liczenia: int,
    osoba_id: int | None,
    kwota_gr: int,
    dodatkowa_gr: int,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO ulga_kwota (ulga, rok_powstania, rok_liczenia, osoba_id, kwota_gr, dodatkowa_gr, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ulga, rok_powstania, rok_liczenia, osoba_id, kwota_gr, dodatkowa_gr, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def cofnij_kwote_ulgi(conn: sqlite3.Connection, kwota_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza kwotę, żeby ślad nie zależał od wiersza, który już nie jest czynny.
    kursor = conn.execute(
        "INSERT INTO ulga_kwota (ulga, rok_powstania, rok_liczenia, osoba_id, kwota_gr, dodatkowa_gr, "
        "cofa_id, powod_cofniecia, utworzono) "
        "SELECT ulga, rok_powstania, rok_liczenia, osoba_id, kwota_gr, dodatkowa_gr, id, ?, ? "
        "FROM ulga_kwota WHERE id = ?",
        (powod, chwila_utc(teraz), kwota_id),
    )
    return int(kursor.lastrowid or 0)


def dodaj_odliczenie_ulgi(
    conn: sqlite3.Connection,
    *,
    ulga_kwota_id: int,
    rok: int,
    miesiac: str | None,
    sposob: str,
    kwota_gr: int,
    obliczenie_id: int | None,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO ulga_odliczenie (ulga_kwota_id, rok, miesiac, sposob, kwota_gr, obliczenie_id, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ulga_kwota_id, rok, miesiac, sposob, kwota_gr, obliczenie_id, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def cofnij_odliczenie_ulgi(conn: sqlite3.Connection, odliczenie_id: int, powod: str, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO ulga_odliczenie (ulga_kwota_id, rok, miesiac, sposob, kwota_gr, obliczenie_id, "
        "cofa_id, powod_cofniecia, utworzono) "
        "SELECT ulga_kwota_id, rok, miesiac, sposob, kwota_gr, obliczenie_id, id, ?, ? "
        "FROM ulga_odliczenie WHERE id = ?",
        (powod, chwila_utc(teraz), odliczenie_id),
    )
    return int(kursor.lastrowid or 0)


@dataclass(frozen=True, slots=True)
class WierszZgloszenia:
    id: int
    rodzaj: str
    ulga: str
    rok: int
    osoba_id: int | None
    # Treść zgłoszenia to JSON z kodeka, typ wybiera rodzaj i ulga.
    tresc: str


_KOLUMNY_ZGLOSZENIA = "w.id, w.rodzaj, w.ulga, w.rok, w.osoba_id, w.tresc"


def wczytaj_zgloszenie(conn: sqlite3.Connection, zgloszenie_id: int) -> WierszZgloszenia | None:
    wiersz: tuple[int, str, str, int, int | None, str] | None = conn.execute(
        f"SELECT {_KOLUMNY_ZGLOSZENIA} FROM ulga_zgloszenie w WHERE w.id = ?", (zgloszenie_id,)
    ).fetchone()
    return None if wiersz is None else WierszZgloszenia(*wiersz)


def czynne_zgloszenie(
    conn: sqlite3.Connection, rodzaj: str, ulga: str, rok: int, osoba_id: int | None
) -> WierszZgloszenia | None:
    # Klucz czynny zgłoszenia ma rodzaj, ulgę, rok i osobę, więc czynny wiersz jest co najwyżej jeden.
    wiersz: tuple[int, str, str, int, int | None, str] | None = conn.execute(
        f"SELECT {_KOLUMNY_ZGLOSZENIA} FROM ulga_zgloszenie w WHERE w.rodzaj = :rodzaj AND w.ulga = :ulga "
        f"AND w.rok = :rok AND w.osoba_id IS :osoba AND {_czynny_wiersz('w', 'ulga_zgloszenie')}",
        {"rodzaj": rodzaj, "ulga": ulga, "rok": rok, "osoba": osoba_id},
    ).fetchone()
    return None if wiersz is None else WierszZgloszenia(*wiersz)


def zgloszenie_czynne(conn: sqlite3.Connection, zgloszenie_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM ulga_zgloszenie w WHERE w.id = ? AND {_czynny_wiersz('w', 'ulga_zgloszenie')}",
        (zgloszenie_id,),
    ).fetchone()
    return wiersz is not None


def dodaj_zgloszenie(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    ulga: str,
    rok: int,
    osoba_id: int | None,
    tresc: str,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO ulga_zgloszenie (rodzaj, ulga, rok, osoba_id, tresc, utworzono) VALUES (?, ?, ?, ?, ?, ?)",
        (rodzaj, ulga, rok, osoba_id, tresc, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def cofnij_zgloszenie(conn: sqlite3.Connection, zgloszenie_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza zgłoszenie, żeby ślad nie zależał od wiersza, który już nie jest czynny.
    kursor = conn.execute(
        "INSERT INTO ulga_zgloszenie (rodzaj, ulga, rok, osoba_id, tresc, cofa_id, powod_cofniecia, utworzono) "
        "SELECT rodzaj, ulga, rok, osoba_id, tresc, id, ?, ? FROM ulga_zgloszenie WHERE id = ?",
        (powod, chwila_utc(teraz), zgloszenie_id),
    )
    return int(kursor.lastrowid or 0)


def uzyto_pozniej(conn: sqlite3.Connection, ulga: str, rok: int, osoba_id: int | None) -> bool:
    # Ulga z tego roku jest zajęta, gdy późniejsze czynne odliczenie z niej korzysta, gdy termomodernizacja ma
    # czynną kwotę z późniejszego roku powstania (limit liczy się przez lata), albo gdy późniejsze doliczenie jest czynne.
    wiersz: tuple[int] = conn.execute(
        "SELECT EXISTS ("
        "SELECT 1 FROM ulga_odliczenie o JOIN ulga_kwota k ON k.id = o.ulga_kwota_id "
        f"WHERE k.ulga = :ulga AND k.osoba_id IS :osoba AND k.rok_powstania <= :rok AND o.rok > :rok "
        f"AND {_czynny_wiersz('o', 'ulga_odliczenie')} AND {_czynny_wiersz('k', 'ulga_kwota')}) "
        "OR (:ulga = 'termomodernizacja' AND EXISTS ("
        "SELECT 1 FROM ulga_kwota k WHERE k.ulga = :ulga AND k.osoba_id IS :osoba AND k.rok_powstania > :rok "
        f"AND {_czynny_wiersz('k', 'ulga_kwota')})) "
        "OR EXISTS ("
        "SELECT 1 FROM ulga_zgloszenie z WHERE z.rodzaj = 'doliczenie' AND z.ulga = :ulga "
        f"AND z.osoba_id IS :osoba AND z.rok > :rok AND {_czynny_wiersz('z', 'ulga_zgloszenie')})",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok},
    ).fetchone()
    return bool(wiersz[0])


def czynna_kwota_ulgi_przed(conn: sqlite3.Connection, ulga: str, rok: int, osoba_id: int | None) -> bool:
    # Historia ulgi to czynna kwota powstała przed rokiem zgłoszenia, a jej odliczenie nie ma znaczenia.
    wiersz: tuple[int] = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM ulga_kwota k WHERE k.ulga = :ulga AND k.osoba_id IS :osoba "
        f"AND k.rok_powstania < :rok AND {_czynny_wiersz('k', 'ulga_kwota')})",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok},
    ).fetchone()
    return bool(wiersz[0])


def czynne_zgloszenia(
    conn: sqlite3.Connection, rodzaj: str, ulga: str, osoba_id: int | None
) -> tuple[WierszZgloszenia, ...]:
    # Zgłoszenia z różnych lat, bo zbycie może przypaść na inny rok niż nabycie.
    wiersze: list[tuple[int, str, str, int, int | None, str]] = conn.execute(
        f"SELECT {_KOLUMNY_ZGLOSZENIA} FROM ulga_zgloszenie w WHERE w.rodzaj = :rodzaj AND w.ulga = :ulga "
        f"AND w.osoba_id IS :osoba AND {_czynny_wiersz('w', 'ulga_zgloszenie')} ORDER BY w.id",
        {"rodzaj": rodzaj, "ulga": ulga, "osoba": osoba_id},
    ).fetchall()
    return tuple(WierszZgloszenia(*wiersz) for wiersz in wiersze)


def suma_odliczen_ulgi_roku_gr(
    conn: sqlite3.Connection, ulga: str, rok_powstania: int, osoba_id: int | None
) -> int:
    # Czynne odliczenia wszystkich kwot ulgi z jednego roku powstania, w groszach. Zbycie nie może ich przekroczyć.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(o.kwota_gr), 0) FROM ulga_odliczenie o JOIN ulga_kwota k ON k.id = o.ulga_kwota_id "
        f"WHERE k.ulga = :ulga AND k.osoba_id IS :osoba AND k.rok_powstania = :rok "
        f"AND {_czynny_wiersz('o', 'ulga_odliczenie')} AND {_czynny_wiersz('k', 'ulga_kwota')}",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok_powstania},
    ).fetchone()
    return int(wiersz[0])


def czynne_kwoty_ulgi(
    conn: sqlite3.Connection, ulga: str, osoba_id: int | None, kolumna_lat: str, rok: int
) -> tuple[KwotaUlgi, ...]:
    # Kolumna lat to rok_powstania albo rok_liczenia; inna nazwa nie wchodzi do zapytania.
    if kolumna_lat not in ("rok_powstania", "rok_liczenia"):
        raise ValueError(f"Nieznana kolumna lat ulgi: {kolumna_lat}.")
    wiersze: list[tuple[int, str, int, int, int | None, int, int]] = conn.execute(
        f"SELECT {_KOLUMNY_KWOTY_ULGI} FROM ulga_kwota w WHERE w.ulga = :ulga AND w.osoba_id IS :osoba "
        f"AND w.{kolumna_lat} = :rok AND {_czynny_wiersz('w', 'ulga_kwota')} ORDER BY w.id",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok},
    ).fetchall()
    return tuple(KwotaUlgi(*wiersz) for wiersz in wiersze)


def suma_kwot_ulgi_przed_gr(conn: sqlite3.Connection, ulga: str, rok: int, osoba_id: int | None) -> int:
    # Czynne kwoty ulgi z lat przed rokiem, w groszach. Tyle zajmuje limit termomodernizacji przed bieżącym zeznaniem.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(k.kwota_gr), 0) FROM ulga_kwota k WHERE k.ulga = :ulga AND k.osoba_id IS :osoba "
        f"AND k.rok_powstania < :rok AND {_czynny_wiersz('k', 'ulga_kwota')}",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok},
    ).fetchone()
    return int(wiersz[0])


def odliczenia_kwoty_przed(conn: sqlite3.Connection, ulga_kwota_id: int, rok: int) -> tuple[tuple[int, int], ...]:
    # Czynne odliczenia jednej kwoty z lat przed rokiem, pogrupowane po roku odliczenia: (rok, kwota w groszach).
    wiersze: list[tuple[int, int]] = conn.execute(
        "SELECT o.rok, SUM(o.kwota_gr) FROM ulga_odliczenie o WHERE o.ulga_kwota_id = ? AND o.rok < ? "
        f"AND o.sposob = 'odliczenie' AND {_czynny_wiersz('o', 'ulga_odliczenie')} GROUP BY o.rok ORDER BY o.rok",
        (ulga_kwota_id, rok),
    ).fetchall()
    return tuple((int(rok_odliczenia), int(gr)) for rok_odliczenia, gr in wiersze)


def odliczenia_ulgi_roku(conn: sqlite3.Connection, ulga: str, rok: int, osoba_id: int | None) -> tuple[int, ...]:
    # Czynne odliczenia z jednego roku zeznania ze wszystkich kwot ulgi osoby, bez odliczeń z zaliczek.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT o.id FROM ulga_odliczenie o JOIN ulga_kwota k ON k.id = o.ulga_kwota_id "
        "WHERE k.ulga = :ulga AND k.osoba_id IS :osoba AND o.rok = :rok AND o.sposob = 'odliczenie' "
        f"AND {_czynny_wiersz('o', 'ulga_odliczenie')} AND {_czynny_wiersz('k', 'ulga_kwota')} ORDER BY o.id",
        {"ulga": ulga, "osoba": osoba_id, "rok": rok},
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def czynne_zgloszenia_wszystkich(conn: sqlite3.Connection, rodzaj: str, ulga: str) -> tuple[WierszZgloszenia, ...]:
    # Zgłoszenia wszystkich osób, bo informacja o kosztach dotyczy także wspólników.
    wiersze: list[tuple[int, str, str, int, int | None, str]] = conn.execute(
        f"SELECT {_KOLUMNY_ZGLOSZENIA} FROM ulga_zgloszenie w WHERE w.rodzaj = :rodzaj AND w.ulga = :ulga "
        f"AND {_czynny_wiersz('w', 'ulga_zgloszenie')} ORDER BY w.id",
        {"rodzaj": rodzaj, "ulga": ulga},
    ).fetchall()
    return tuple(WierszZgloszenia(*wiersz) for wiersz in wiersze)


@dataclass(frozen=True, slots=True)
class WierszZgloszeniaRoku:
    id: int
    rodzaj: str
    ulga: str
    osoba_id: int | None
    utworzono: str


def zgloszenia_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszZgloszeniaRoku, ...]:
    # Czynne zgłoszenia wszystkich osób za rok, w kolejności wpisania, do listy ulg.
    wiersze: list[tuple[int, str, str, int | None, str]] = conn.execute(
        f"SELECT w.id, w.rodzaj, w.ulga, w.osoba_id, w.utworzono FROM ulga_zgloszenie w "
        f"WHERE w.rok = :rok AND {_czynny_wiersz('w', 'ulga_zgloszenie')} ORDER BY w.id",
        {"rok": rok},
    ).fetchall()
    return tuple(WierszZgloszeniaRoku(*wiersz) for wiersz in wiersze)
