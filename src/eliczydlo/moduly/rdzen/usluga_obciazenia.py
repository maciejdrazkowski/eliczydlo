"""Usługa obciążeń udziałów: zastaw i użytkowanie części udziałów, ich stan na dzień, koniec i zapis.

Zapisy idą w transakcji razem z dziennikiem. Liczba obciążonych udziałów nie może przekroczyć udziałów wspólnika
w dniu początku, a nakładanie się okien tego samego klucza pilnuje baza. Ta usługa nie importuje
`usluga_ksiega_udzialow`, bo tamta woła ją przy liście wspólników.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_ksiega_udzialow
from eliczydlo.moduly.rdzen import baza_obciazenia as baza
from eliczydlo.moduly.rdzen.dane_obciazenia import (
    Obciazenie,
    StanObciazenia,
    ZakonczObciazenie,
    ZapiszObciazenie,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.obciazenie_nie_ma",
    "rdzen.obciazenie_koniec_przed",
)

_ZAPISANIE = "rdzen.obciazenie_zapisz"
_ZAKONCZENIE = "rdzen.obciazenie_zakoncz"


def obciazenia_na_dzien(k: Kontekst, dzien: date) -> tuple[StanObciazenia, ...]:
    """Obciążenia obowiązujące tego dnia. Dzień końca też należy do okna."""
    return tuple(
        StanObciazenia(
            id=wiersz.id,
            udzialowiec_id=wiersz.udzialowiec_id,
            nazwa=wiersz.nazwa,
            rodzaj=Obciazenie(wiersz.rodzaj),
            na_rzecz=wiersz.na_rzecz,
            liczba=wiersz.liczba,
            prawo_glosu=wiersz.prawo_glosu,
            okno=Okno(od=wiersz.od, do=wiersz.do),
        )
        for wiersz in baza.obciazenia_na_dzien(k.conn, dzien)
    )


def zdanie_obciazenia(stan: StanObciazenia) -> str:
    """Zdanie do listy wspólników, np. „A: zastaw na 10 udziałach, odbiorca: Bank X, od 01.03.2027.”."""
    udzialy = "udziale" if stan.liczba == 1 else "udziałach"
    zdanie = (
        f"{stan.nazwa}: {_rodzaj_tekst(stan.rodzaj)} na {stan.liczba} {udzialy}, "
        f"odbiorca: {stan.na_rzecz}, od {stan.okno.od:%d.%m.%Y}."
    )
    if stan.prawo_glosu:
        zdanie += f" Prawo głosu wykonuje {_kto_glosuje(stan.rodzaj)}."
    return zdanie


def zapisz_obciazenie(k: Kontekst, p: ZapiszObciazenie) -> None:
    """Zapisuje obciążenie od dnia początku. Liczba nie może przekroczyć udziałów wspólnika tego dnia."""
    _czynny_wspolnik(k, p.udzialowiec_id)
    if p.liczba > _udzialy_na_dzien(k, p.udzialowiec_id, p.od):
        raise Odmowa(
            "rdzen.za_malo_udzialow",
            "Wspólnik nie ma tylu udziałów.",
            "Popraw liczbę.",
            pole="liczba",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _ZAPISANIE)
        obciazenie_id = baza.wstaw_obciazenie(
            k.conn,
            k.zegar.teraz(),
            udzialowiec_id=p.udzialowiec_id,
            rodzaj=p.rodzaj.value,
            na_rzecz=p.na_rzecz,
            liczba=p.liczba,
            prawo_glosu=p.prawo_glosu,
            od=p.od,
        )
        dziennik.zapisz(k, _ZAPISANIE, baza.TABELA_OBCIAZENIA, obciazenie_id, None, p)


def zakoncz_obciazenie(k: Kontekst, p: ZakonczObciazenie) -> None:
    """Kończy czynne obciążenie ostatnim dniem. Dzień przed początkiem odmawia, a dzień początku jest dozwolony."""
    wiersz = baza.czynne_obciazenie(k.conn, p.id)
    if wiersz is None:
        raise Odmowa(
            "rdzen.obciazenie_nie_ma",
            "Nie ma czynnego obciążenia o tym numerze.",
            "Wybierz obciążenie z listy.",
            pole="id",
        )
    if p.ostatni_dzien < wiersz.od:
        raise Odmowa(
            "rdzen.obciazenie_koniec_przed",
            "Koniec jest wcześniejszy niż początek.",
            "Popraw datę.",
            pole="ostatni_dzien",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _ZAKONCZENIE)
        baza.ustaw_koniec(k.conn, p.id, p.ostatni_dzien)
        dziennik.zapisz(k, _ZAKONCZENIE, baza.TABELA_OBCIAZENIA, p.id, wiersz, p)


def _rodzaj_tekst(rodzaj: Obciazenie) -> str:
    match rodzaj:
        case Obciazenie.ZASTAW:
            return "zastaw"
        case Obciazenie.UZYTKOWANIE:
            return "użytkowanie"
        case _:
            assert_never(rodzaj)


def _kto_glosuje(rodzaj: Obciazenie) -> str:
    match rodzaj:
        case Obciazenie.ZASTAW:
            return "zastawnik"
        case Obciazenie.UZYTKOWANIE:
            return "użytkownik"
        case _:
            assert_never(rodzaj)


def _czynny_wspolnik(k: Kontekst, udzialowiec_id: int) -> None:
    wiersz = baza_ksiega_udzialow.udzialowiec(k.conn, udzialowiec_id)
    if wiersz is None or wiersz.wycofany:
        raise Odmowa(
            "rdzen.udzialowiec_nie_ma",
            "Nie ma czynnego wspólnika o tym numerze.",
            "Wybierz wspólnika z listy.",
            pole="udzialowiec_id",
        )


def _udzialy_na_dzien(k: Kontekst, udzialowiec_id: int, dzien: date) -> int:
    # Ruch wchodzi od dnia skutecznego, tak samo jak w księdze, więc stan jest ten sam co w liście wspólników.
    return sum(
        ruch.liczba
        for ruch in baza_ksiega_udzialow.czynne_ruchy(k.conn)
        if ruch.udzialowiec_id == udzialowiec_id and ruch.dzien_skuteczny <= dzien
    )


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
