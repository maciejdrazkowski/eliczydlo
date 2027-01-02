"""SQL tabeli `cit_cfc_rok`: odczyt i zapisy przez `silnik.baza.zapis`. Nic tu nie liczy i nie sprawdza reguł."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_cfc import DaneStatusuCfc, JednostkaCfc, KwotyPodatkuCfc, PanstwoCfc
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

_TABELA = "cit_cfc_rok"

# Wiersz czynny nie ma cofnięcia, a cofnięcie jest osobnym wierszem z `cofa_id`. Tak samo w każdym zapytaniu o czynne.
sql_czynne = "c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_cfc_rok d WHERE d.cofa_id = c.id)"

# Dane jednostki w kolejności kolumn. `do` cytuje się, bo to słowo kluczowe SQL.
_POLA: tuple[str, ...] = (
    "id", "nazwa", "kraj", "od", "do", "panstwo", "udzial", "kontrola_faktyczna",
    "przychody_gr", "przychody_pasywne_gr", "podatek_zaplacony_gr", "podatek_polski_hipotetyczny_gr",
    "aktywa_gr", "aktywa_pasywne_gr", "aktywa_do_proporcji_gr", "dochod_gr", "koszty_zatrudnienia_gr",
    "umorzenie_gr", "przychody_od_niepowiazanych_gr", "istotna_dzialalnosc_ue", "udzial_w_zysku",
    "dni_kontroli", "dni_roku", "liczba_podatnikow", "udzial_wykazany", "udzial_dowiedziony",
    "dywidenda_gr", "dochod_ze_zbycia_gr", "podatek_zagraniczny_gr", "podatek_jednostki_zaleznej_gr",
)
_KOLUMNY = ", ".join('c."do"' if pole == "do" else f"c.{pole}" for pole in _POLA)


@dataclass(frozen=True, slots=True)
class Zapis:
    id: int
    nazwa: str
    cofa_id: int | None
    cofnieta: bool


def wczytaj(conn: sqlite3.Connection, cfc_id: int) -> Zapis | None:
    wiersz = conn.execute(
        "SELECT c.id, c.nazwa, c.cofa_id, EXISTS (SELECT 1 FROM cit_cfc_rok d WHERE d.cofa_id = c.id) "
        "FROM cit_cfc_rok AS c WHERE c.id = ?",
        (cfc_id,),
    ).fetchone()
    if wiersz is None:
        return None
    id_, nazwa, cofa_id, cofnieta = wiersz
    if not isinstance(id_, int) or not isinstance(nazwa, str):
        raise ValueError("Wiersz cit_cfc_rok ma kolumny innego typu. To błąd programu.")
    return Zapis(
        id=id_,
        nazwa=nazwa,
        cofa_id=cofa_id if isinstance(cofa_id, int) else None,
        cofnieta=bool(cofnieta),
    )


def czynne_w_okresie(conn: sqlite3.Connection, rok: Okres) -> tuple[JednostkaCfc, ...]:
    """Czynne jednostki, których rok kończy się w podanym roku podatkowym spółki."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_cfc_rok AS c WHERE {sql_czynne} "
        'AND c."do" BETWEEN ? AND ? ORDER BY c."do", c.id',
        (rok.od.isoformat(), rok.do.isoformat()),
    ).fetchall()
    return tuple(_jednostka(wiersz) for wiersz in wiersze)


def czynne_przed(conn: sqlite3.Connection, nazwa: str, kraj: str, dzien: date) -> tuple[JednostkaCfc, ...]:
    """Czynne wpisy tej samej jednostki (nazwa i kraj), których rok kończy się przed podanym dniem."""
    wiersze = conn.execute(
        f'SELECT {_KOLUMNY} FROM cit_cfc_rok AS c WHERE {sql_czynne} '
        'AND c.nazwa = ? AND c.kraj = ? AND c."do" < ? ORDER BY c."do", c.id',
        (nazwa, kraj, dzien.isoformat()),
    ).fetchall()
    return tuple(_jednostka(wiersz) for wiersz in wiersze)


def dodaj(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA, naglowek, teraz=teraz)


def cofnij(conn: sqlite3.Connection, cfc_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA, cfc_id, powod=powod, teraz=teraz)


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise ValueError("Wiersz cit_cfc_rok ma kolumnę innego typu. To błąd programu.")
    return wartosc


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int):
        raise ValueError("Wiersz cit_cfc_rok ma kolumnę innego typu. To błąd programu.")
    return wartosc


def _jednostka(wiersz: tuple[object, ...]) -> JednostkaCfc:
    p = dict(zip(_POLA, wiersz, strict=True))
    udzial_dowiedziony = p["udzial_dowiedziony"]
    return JednostkaCfc(
        id=_liczba(p["id"]),
        nazwa=_tekst(p["nazwa"]),
        kraj=_tekst(p["kraj"]),
        rok=Okres(date.fromisoformat(_tekst(p["od"])), date.fromisoformat(_tekst(p["do"]))),
        status=DaneStatusuCfc(
            panstwo=PanstwoCfc(_tekst(p["panstwo"])),
            udzial=Decimal(_tekst(p["udzial"])),
            kontrola_faktyczna=_liczba(p["kontrola_faktyczna"]) == 1,
            przychody=z_groszy(_liczba(p["przychody_gr"])),
            przychody_pasywne=z_groszy(_liczba(p["przychody_pasywne_gr"])),
            podatek_zaplacony=z_groszy(_liczba(p["podatek_zaplacony_gr"])),
            podatek_polski_hipotetyczny=z_groszy(_liczba(p["podatek_polski_hipotetyczny_gr"])),
            aktywa=z_groszy(_liczba(p["aktywa_gr"])),
            aktywa_pasywne=z_groszy(_liczba(p["aktywa_pasywne_gr"])),
            aktywa_do_proporcji=z_groszy(_liczba(p["aktywa_do_proporcji_gr"])),
            dochod=z_groszy(_liczba(p["dochod_gr"])),
            koszty_zatrudnienia=z_groszy(_liczba(p["koszty_zatrudnienia_gr"])),
            umorzenie=z_groszy(_liczba(p["umorzenie_gr"])),
            przychody_od_niepowiazanych_w_panstwie=z_groszy(_liczba(p["przychody_od_niepowiazanych_gr"])),
            istotna_dzialalnosc_ue=_liczba(p["istotna_dzialalnosc_ue"]) == 1,
        ),
        podatek=KwotyPodatkuCfc(
            udzial_w_zysku=Decimal(_tekst(p["udzial_w_zysku"])),
            dni_kontroli=_liczba(p["dni_kontroli"]),
            dni_roku=_liczba(p["dni_roku"]),
            liczba_podatnikow=_liczba(p["liczba_podatnikow"]),
            udzial_wykazany=_liczba(p["udzial_wykazany"]) == 1,
            udzial_dowiedziony=None if udzial_dowiedziony is None else Decimal(_tekst(udzial_dowiedziony)),
            dywidenda=z_groszy(_liczba(p["dywidenda_gr"])),
            dochod_ze_zbycia=z_groszy(_liczba(p["dochod_ze_zbycia_gr"])),
            podatek_zagraniczny=z_groszy(_liczba(p["podatek_zagraniczny_gr"])),
            podatek_jednostki_zaleznej=z_groszy(_liczba(p["podatek_jednostki_zaleznej_gr"])),
        ),
    )
