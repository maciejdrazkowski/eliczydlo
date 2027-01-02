"""SQL modułu PIT dla inwestycji zwolnionych i informacji o dochodach: kartoteka decyzji, kwoty miesięczne, pomoc, utrata i informacje. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.pit.dane_informacje import DodajInformacje, InformacjaPit, RodzajInformacji, ZrodloInformacji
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


_WierszInformacji = tuple[int, int, str, str, str, str, int, int, int, int, int | None, str | None]


def _informacja(wiersz: _WierszInformacji) -> InformacjaPit:
    (id_, rok, rodzaj, platnik_nazwa, platnik_nip, zrodlo, przychod, koszty, zaliczka, skladki, zwolnione, uwagi) = wiersz
    przychod_zl = z_groszy(przychod)
    koszty_zl = z_groszy(koszty)
    return InformacjaPit(
        id=id_,
        rok=rok,
        rodzaj=RodzajInformacji(rodzaj),
        platnik_nazwa=platnik_nazwa,
        platnik_nip=platnik_nip,
        zrodlo=ZrodloInformacji(zrodlo),
        przychod=przychod_zl,
        koszty=koszty_zl,
        # Dochód przed zwolnieniem, może być ujemny.
        dochod=przychod_zl - koszty_zl,
        zaliczka=z_groszy(zaliczka),
        skladki_spoleczne=z_groszy(skladki),
        zwolnione=None if zwolnione is None else z_groszy(zwolnione),
        uwagi=uwagi,
    )


def dodaj_informacje(conn: sqlite3.Connection, osoba_id: int | None, p: DodajInformacje, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO informacja_pit (rok, osoba_id, rodzaj, platnik_nazwa, platnik_nip, zrodlo, przychod_gr, "
        "koszty_gr, zaliczka_gr, skladki_spoleczne_gr, zwolnione_gr, uwagi, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.rok,
            osoba_id,
            p.rodzaj.value,
            p.platnik_nazwa,
            p.platnik_nip,
            p.zrodlo.value,
            na_grosze(p.przychod),
            na_grosze(p.koszty),
            na_grosze(p.zaliczka),
            na_grosze(p.skladki_spoleczne),
            None if p.zwolnione is None else na_grosze(p.zwolnione),
            p.uwagi,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wycofaj_informacje(conn: sqlite3.Connection, informacja_id: int, teraz: datetime) -> bool:
    # Warunek `wycofano IS NULL` nie pozwala wycofać dwa razy. Wiersz zostaje w bazie.
    kursor = conn.execute(
        "UPDATE informacja_pit SET wycofano = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), informacja_id),
    )
    return kursor.rowcount > 0


def czynne_informacje(conn: sqlite3.Connection, rok: int, osoba_id: int | None) -> tuple[InformacjaPit, ...]:
    wiersze: list[_WierszInformacji] = conn.execute(
        "SELECT id, rok, rodzaj, platnik_nazwa, platnik_nip, zrodlo, przychod_gr, koszty_gr, zaliczka_gr, "
        "skladki_spoleczne_gr, zwolnione_gr, uwagi FROM informacja_pit "
        "WHERE rok = ? AND osoba_id IS ? AND wycofano IS NULL ORDER BY id",
        (rok, osoba_id),
    ).fetchall()
    return tuple(_informacja(wiersz) for wiersz in wiersze)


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
