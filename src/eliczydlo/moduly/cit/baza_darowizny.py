"""SQL tabeli `cit_darowizna`: odczyt i zapisy przez `silnik.baza.zapis`. Nic tu nie liczy i nie sprawdza reguł."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_darowizny import CelDarowizny, KierunekDarowizny, RodzajDarowizny
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

_TABELA = "cit_darowizna"

# Wiersz czynny nie ma cofnięcia, a cofnięcie jest osobnym wierszem z `cofa_id`. Tak samo w każdym zapytaniu o czynne.
sql_czynne = "d.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_darowizna c WHERE c.cofa_id = d.id)"

_KOLUMNY = (
    "d.id, d.kierunek, d.data, d.kwota_gr, d.cel, d.kontrahent, d.identyfikator, d.adres, d.udokumentowana, "
    "d.obdarowany_wykluczony, d.zaliczona_do_kosztow, d.rodzaj_darowizny, d.rzecz_kompletna_do_12_lat, "
    "d.osoba_prawna, d.cofa_id, "
    "EXISTS (SELECT 1 FROM cit_darowizna c WHERE c.cofa_id = d.id) AS cofnieta"
)


@dataclass(frozen=True, slots=True)
class Zapis:
    id: int
    kierunek: KierunekDarowizny
    data: date
    kwota: Decimal
    cel: CelDarowizny | None
    kontrahent: str
    identyfikator: str | None
    adres: str
    udokumentowana: bool | None
    obdarowany_wykluczony: bool | None
    zaliczona_do_kosztow: bool | None
    rodzaj: RodzajDarowizny | None
    rzecz_kompletna_do_12_lat: bool | None
    osoba_prawna: bool | None
    cofa_id: int | None
    cofnieta: bool


def wczytaj(conn: sqlite3.Connection, darowizna_id: int) -> Zapis | None:
    wiersz = conn.execute(f"SELECT {_KOLUMNY} FROM cit_darowizna AS d WHERE d.id = ?", (darowizna_id,)).fetchone()
    return None if wiersz is None else _zapis(wiersz)


def czynne_w_okresie(conn: sqlite3.Connection, okres: Okres) -> tuple[Zapis, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_darowizna AS d WHERE {sql_czynne} AND d.data BETWEEN ? AND ? ORDER BY d.data, d.id",
        (okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def dodaj(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA, naglowek, teraz=teraz)


def cofnij(conn: sqlite3.Connection, darowizna_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA, darowizna_id, powod=powod, teraz=teraz)


def _bool(wartosc: object) -> bool | None:
    return None if wartosc is None else bool(wartosc)


def _zapis(w: tuple[object, ...]) -> Zapis:
    (
        id_, kierunek, dzien, kwota_gr, cel, kontrahent, identyfikator, adres, udokumentowana,
        wykluczony, w_kosztach, rodzaj, rzecz, osoba_prawna, cofa_id, cofnieta,
    ) = w
    if not isinstance(id_, int) or not isinstance(kwota_gr, int) or not isinstance(dzien, str):
        raise ValueError("Wiersz cit_darowizna ma kolumny innego typu. To błąd programu.")
    return Zapis(
        id=id_,
        kierunek=KierunekDarowizny(kierunek),
        data=date.fromisoformat(dzien),
        kwota=z_groszy(kwota_gr),
        cel=None if cel is None else CelDarowizny(cel),
        kontrahent=str(kontrahent),
        identyfikator=identyfikator if isinstance(identyfikator, str) else None,
        adres=str(adres),
        udokumentowana=_bool(udokumentowana),
        obdarowany_wykluczony=_bool(wykluczony),
        zaliczona_do_kosztow=_bool(w_kosztach),
        rodzaj=None if rodzaj is None else RodzajDarowizny(rodzaj),
        rzecz_kompletna_do_12_lat=_bool(rzecz),
        osoba_prawna=_bool(osoba_prawna),
        cofa_id=cofa_id if isinstance(cofa_id, int) else None,
        cofnieta=bool(cofnieta),
    )
