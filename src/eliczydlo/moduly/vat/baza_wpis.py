"""SQL ewidencji VAT: zamiana wpisu na nagłówek i pozycje, odczyt wpisów. Bez reguł i bez dziennika."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, RodzajWpisu, ZapisanyWpis
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import dodaj_zapis, stornuj
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.okres import Okres

_TABELA = "vat_wpis"
_KWOTY = "vat_wpis_kwota"
_OZNACZENIA = "vat_wpis_oznaczenie"
# Wpis jest czynny, gdy nie jest storno i żaden storno go nie odwrócił. Para wpis i storno nie wchodzi do odczytów.
_CZYNNY = (
    "w.rodzaj_zapisu <> 'storno' AND NOT EXISTS "
    "(SELECT 1 FROM vat_wpis c WHERE c.koryguje_id = w.id AND c.rodzaj_zapisu = 'storno')"
)


@dataclass(frozen=True, slots=True)
class NaglowekWpisu:
    id: int
    dowod: str
    nr_kontrahenta: str | None
    nazwa_kontrahenta: str | None
    okres: str
    rodzaj: str
    wartosc_gr: int | None
    czynny: bool


def klucz_miesiaca(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _miesiac(okres: Okres) -> str:
    ostatni = calendar.monthrange(okres.od.year, okres.od.month)[1]
    if okres.od.day != 1 or okres.do.day != ostatni or okres.do.month != okres.od.month or okres.do.year != okres.od.year:
        raise ValueError(f"Wpis VAT dotyczy jednego pełnego miesiąca, podano {okres.od} do {okres.do}.")
    return klucz_miesiaca(okres.od)


def _zakres(okres: Okres) -> tuple[str, str]:
    # Kwartał to trzy miesiące, a klucze RRRR-MM porządkują się tekstowo.
    return klucz_miesiaca(okres.od), klucz_miesiaca(okres.do)


def _tekst(wartosc: Decimal | None) -> str | None:
    # Normalizacja daje ten sam zapis dla 0.23 i 0.230, bo klucz czynny porównuje tekst.
    return None if wartosc is None else format(wartosc.normalize(), "f")


def _gr(kwota: Decimal | None) -> int | None:
    return None if kwota is None else na_grosze(kwota)


def _bit(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _data(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def naglowek(w: NowyWpis) -> dict[str, SqlWartosc]:
    return {
        "rodzaj_zapisu": "pierwotny",
        "rodzaj": w.rodzaj.name.lower(),
        "okres": _miesiac(w.okres),
        "dowod": w.dowod,
        "data_wystawienia": w.data_wystawienia.isoformat(),
        "data_sprzedazy": _data(w.data_sprzedazy),
        "data_obowiazku": _data(w.data_obowiazku),
        "data_wplywu": _data(w.data_wplywu),
        "nr_ksef": w.nr_ksef,
        "off": int(w.off),
        "bfk": int(w.bfk),
        "typ_dokumentu": w.typ_dokumentu,
        "faktura_sprzedazy_id": w.faktura_sprzedazy_id,
        "faktura_zakupu_id": w.faktura_zakupu_id,
        "kraj": w.kraj,
        "nr_kontrahenta": w.nr_kontrahenta,
        "nazwa_kontrahenta": w.nazwa_kontrahenta,
        "waluta": w.waluta,
        "kwota_wal": _tekst(w.kwota_wal),
        "kurs": _tekst(w.kurs),
        "tabela_nbp": w.tabela_nbp,
        "stawka": _tekst(w.stawka),
        "wartosc_gr": _gr(w.wartosc),
        "ilosc": _tekst(w.ilosc),
        "opis": w.opis,
        "prawo_do_odliczenia": None if w.prawo_do_odliczenia is None else w.prawo_do_odliczenia.name.lower(),
        "proporcja": _tekst(w.proporcja),
        "srodek_trwaly": _bit(w.srodek_trwaly),
        "podatek_dokumentu_gr": _gr(w.podatek_dokumentu),
        "udzial_pojazdu": _tekst(w.udzial_pojazdu),
        "kasowa": int(w.kasowa),
        "nabywca_czynny": _bit(w.nabywca_czynny),
        "tp": int(w.tp),
        "powod_braku_vat": w.powod_braku_vat,
        "data_powrotu": _data(w.data_powrotu),
        "call_off_id": w.call_off_id,
        "wylaczenie_id": w.wylaczenie_id,
        "zaplata_id": w.zaplata_id,
    }


def pozycje(w: NowyWpis) -> dict[str, list[dict[str, SqlWartosc]]]:
    kwoty: list[dict[str, SqlWartosc]] = [{"pole": kwota.pole, "kwota_gr": na_grosze(kwota.kwota)} for kwota in w.kwoty]
    oznaczenia: list[dict[str, SqlWartosc]] = [{"kod": kod} for kod in w.oznaczenia]
    return {_KWOTY: kwoty, _OZNACZENIA: oznaczenia}


def zapisz(conn: sqlite3.Connection, w: NowyWpis, teraz: datetime) -> int:
    return dodaj_zapis(conn, _TABELA, naglowek(w), pozycje(w), teraz=teraz)


def storno(conn: sqlite3.Connection, wpis_id: int, powod: str, teraz: datetime) -> int:
    return stornuj(conn, _TABELA, wpis_id, naglowek={}, powod=powod, teraz=teraz)


def naglowek_wpisu(conn: sqlite3.Connection, wpis_id: int) -> NaglowekWpisu | None:
    wiersz: tuple[int, str, str | None, str | None, str, str, int | None, int] | None = conn.execute(
        f"""SELECT w.id, w.dowod, w.nr_kontrahenta, w.nazwa_kontrahenta, w.okres, w.rodzaj, w.wartosc_gr,
            ({_CZYNNY}) FROM vat_wpis AS w WHERE w.id = ?""",
        (wpis_id,),
    ).fetchone()
    if wiersz is None:
        return None
    (id_, dowod, nr_kontrahenta, nazwa_kontrahenta, okres, rodzaj, wartosc_gr, czynny) = wiersz
    return NaglowekWpisu(id_, dowod, nr_kontrahenta, nazwa_kontrahenta, okres, rodzaj, wartosc_gr, bool(czynny))


def suma_kwot_gr(conn: sqlite3.Connection, wpis_id: int) -> int:
    wiersz: tuple[int] = conn.execute(
        f"SELECT COALESCE(SUM(kwota_gr), 0) FROM {_KWOTY} WHERE wpis_id = ?", (wpis_id,)
    ).fetchone()
    return int(wiersz[0])


def kwoty_gr(conn: sqlite3.Connection, wpis_id: int) -> tuple[KwotaPola, ...]:
    wiersze: list[tuple[str, int]] = conn.execute(
        f"SELECT pole, kwota_gr FROM {_KWOTY} WHERE wpis_id = ? ORDER BY id", (wpis_id,)
    ).fetchall()
    return tuple(KwotaPola(pole, z_groszy(gr)) for pole, gr in wiersze)


def zapisany(conn: sqlite3.Connection, wpis_id: int) -> ZapisanyWpis:
    wiersz: tuple[int, str, str, int | None] = conn.execute(
        "SELECT id, okres, rodzaj, koryguje_id FROM vat_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()
    id_, okres, rodzaj, koryguje_id = wiersz
    return ZapisanyWpis(
        id=id_,
        okres=_okres(okres),
        rodzaj=RodzajWpisu[rodzaj.upper()],
        kwoty=kwoty_gr(conn, id_),
        storno_do=koryguje_id,
    )


def wiersze_okresu(conn: sqlite3.Connection, okres: Okres) -> tuple[ZapisanyWpis, ...]:
    od, do = _zakres(okres)
    identyfikatory: list[tuple[int]] = conn.execute(
        f"SELECT w.id FROM {sql_czynne(_TABELA)} AS w WHERE w.okres BETWEEN ? AND ? ORDER BY w.okres, w.id",
        (od, do),
    ).fetchall()
    return tuple(zapisany(conn, id_) for (id_,) in identyfikatory)


def sprzedaz_okresu(
    conn: sqlite3.Connection, okres: Okres, rodzaje: tuple[RodzajWpisu, ...], pola: tuple[str, ...]
) -> list[tuple[int, str | None, str, str, Decimal, bool | None]]:
    # Odczyt dla SprzedazWpisana: id wpisu, dzień obowiązku, rodzaj, pole, kwota i środek trwały. Tylko czynne wpisy
    # i tylko wskazane pola, bo pole podatku nie jest sprzedażą.
    od, do = _zakres(okres)
    znaki = ", ".join("?" for _ in rodzaje)
    znaki_pol = ", ".join("?" for _ in pola)
    wiersze: list[tuple[int, str | None, str, str, int, int | None]] = conn.execute(
        f"""SELECT w.id, w.data_obowiazku, w.rodzaj, k.pole, k.kwota_gr, w.srodek_trwaly
            FROM {sql_czynne(_TABELA)} AS w JOIN {_KWOTY} AS k ON k.wpis_id = w.id
            WHERE w.okres BETWEEN ? AND ? AND w.rodzaj IN ({znaki}) AND k.pole IN ({znaki_pol}) AND {_CZYNNY}
            ORDER BY w.okres, w.id, k.id""",
        (od, do, *(rodzaj.name.lower() for rodzaj in rodzaje), *pola),
    ).fetchall()
    return [
        (id_, dzien, rodzaj, pole, z_groszy(gr), None if srodek is None else bool(srodek))
        for id_, dzien, rodzaj, pole, gr, srodek in wiersze
    ]


def korekty_okresu(conn: sqlite3.Connection, okres: Okres) -> list[tuple[int, str, str | None, str, int]]:
    # Czynne wpisy korekty naliczonego: id, miesiąc, opis, dowód i suma kwot ze znakiem (w groszach).
    od, do = _zakres(okres)
    wiersze: list[tuple[int, str, str | None, str, int]] = conn.execute(
        f"""SELECT w.id, w.okres, w.opis, w.dowod, COALESCE(SUM(k.kwota_gr), 0)
            FROM {sql_czynne(_TABELA)} AS w LEFT JOIN {_KWOTY} AS k ON k.wpis_id = w.id
            WHERE w.okres BETWEEN ? AND ? AND w.rodzaj = 'korekta_naliczonego' AND {_CZYNNY}
            GROUP BY w.id ORDER BY w.okres, w.id""",
        (od, do),
    ).fetchall()
    return wiersze


def powtorzony_wpis(conn: sqlite3.Connection, w: NowyWpis) -> bool:
    # Ten sam rodzaj, faktura, stawka i środek trwały to ta sama faktura w ewidencji. Zwykły zakup nie ma faktury, więc tu się nie sprawdza.
    wiersz: tuple[int] | None = conn.execute(
        f"""SELECT 1 FROM vat_wpis AS w WHERE w.rodzaj = ? AND w.faktura_sprzedazy_id IS ? AND w.faktura_zakupu_id IS ?
            AND w.stawka IS ? AND w.srodek_trwaly IS ? AND {_CZYNNY} LIMIT 1""",
        (
            w.rodzaj.name.lower(),
            w.faktura_sprzedazy_id,
            w.faktura_zakupu_id,
            _tekst(w.stawka),
            _bit(w.srodek_trwaly),
        ),
    ).fetchone()
    return wiersz is not None


def _okres(klucz: str) -> Okres:
    return Okres.miesiac(int(klucz[:4]), int(klucz[5:]))


def ostatni_dzien(klucz: str) -> date:
    return _okres(klucz).do
