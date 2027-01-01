"""Zapis, storno, cofnięcie i dopięcie wiersza.

Każda funkcja wymaga otwartej transakcji i nie pisze do dziennika; robi to usługa. Zapis
z pozycjami wstawia nagłówek i pozycje bez zatwierdzenia, a zatwierdza na końcu, bo wyzwalacz
storna sprawdza wtedy gotowe pozycje. Odmowy wyzwalaczy przychodzą jako `sqlite3.IntegrityError`,
a zamienia je `bledy.jako_odmowa`.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli, SqlWartosc

_NAZWA = re.compile(r"[a-z][a-z0-9_]*")
# Kolumny nagłówka, których storno nie kopiuje. Wywołujący ich też nie podaje.
_NIE_KOPIUJE = frozenset(
    {"id", "utworzono", "zatwierdzono", "rodzaj_zapisu", "koryguje_id", "powod_korekty"}
)
# Kolumny, których cofnięcie nie kopiuje. Pozostałe dane cofanego wiersza idą do wiersza cofającego.
_NIE_POWTARZA_COFNIECIA = frozenset({"id", "utworzono", "cofa_id", "powod_cofniecia"})


def dodaj_zapis(
    conn: sqlite3.Connection,
    tabela: str,
    naglowek: Mapping[str, SqlWartosc],
    pozycje: Mapping[str, Sequence[Mapping[str, SqlWartosc]]] = {},
    *,
    teraz: datetime,
) -> int:
    """Wstawia nagłówek i pozycje. Tabela z zatwierdzeniem dostaje je na końcu.

    Klucz `pozycje` to nazwa tabeli pozycji z opisu. Każdy wiersz dostaje numer nagłówka
    z klucza tej pozycji.
    """
    opis = _opis(tabela)
    _wymaga_transakcji(conn)
    chwila = chwila_utc(teraz)
    zapis_id = _wstaw(conn, tabela, _z_utworzono(naglowek, chwila))
    _wstaw_pozycje(conn, tabela, opis, zapis_id, pozycje, chwila)
    if _zatwierdzana(opis):
        _zatwierdz(conn, tabela, zapis_id, chwila)
    return zapis_id


def stornuj(
    conn: sqlite3.Connection,
    tabela: str,
    zapis_id: int,
    *,
    naglowek: Mapping[str, SqlWartosc],
    powod: str,
    teraz: datetime,
) -> int:
    """Wstawia storno zapisu: kopię nagłówka i pozycji ze zmienionym znakiem kwot."""
    opis = _opis(tabela)
    if opis.klasa is not Klasa.ZAPIS:
        raise ValueError(f"Tabela {tabela}: storno dotyczy tylko zapisu, nie {opis.klasa}.")
    _wymaga_transakcji(conn)
    _sprawdz_naglowek(naglowek)
    chwila = chwila_utc(teraz)
    oryginal = _wiersz(conn, tabela, zapis_id)
    dopinane = frozenset(opis.dopinane)
    # Wartość dopinana zostaje pusta, żeby storno mogło ją dopiąć na nowo.
    kopia: dict[str, SqlWartosc] = {
        kolumna: None if kolumna in dopinane else _odwroc(kolumna, wartosc)
        for kolumna, wartosc in oryginal.items()
        if kolumna not in _NIE_KOPIUJE
    }
    kopia.update(naglowek)
    kopia |= {"rodzaj_zapisu": "storno", "koryguje_id": zapis_id, "powod_korekty": powod}
    storno_id = _wstaw(conn, tabela, _z_utworzono(kopia, chwila))
    for poz in opis.pozycje:
        for wiersz in _wiersze(conn, poz.tabela, poz.klucz, zapis_id):
            kopia_pozycji: dict[str, SqlWartosc] = {
                kolumna: _odwroc(kolumna, wartosc)
                for kolumna, wartosc in wiersz.items()
                if kolumna not in ("id", "utworzono")
            }
            kopia_pozycji[poz.klucz] = storno_id
            _wstaw(conn, poz.tabela, _z_utworzono(kopia_pozycji, chwila))
    if _zatwierdzana(opis):
        _zatwierdz(conn, tabela, storno_id, chwila)
    return storno_id


def cofnij(
    conn: sqlite3.Connection,
    tabela: str,
    wiersz_id: int,
    *,
    powod: str,
    teraz: datetime,
) -> int:
    """Wstawia wiersz cofający decyzję, z danymi cofanego, bo kolumny NOT NULL tego wymagają."""
    opis = _opis(tabela)
    if opis.klasa is not Klasa.DECYZJA:
        raise ValueError(f"Tabela {tabela}: cofnięcie dotyczy tylko decyzji, nie {opis.klasa}.")
    _wymaga_transakcji(conn)
    chwila = chwila_utc(teraz)
    oryginal = _wiersz(conn, tabela, wiersz_id)
    kopia: dict[str, SqlWartosc] = {
        kolumna: wartosc
        for kolumna, wartosc in oryginal.items()
        if kolumna not in _NIE_POWTARZA_COFNIECIA
    }
    kopia |= {"cofa_id": wiersz_id, "powod_cofniecia": powod}
    return _wstaw(conn, tabela, _z_utworzono(kopia, chwila))


def dopnij(
    conn: sqlite3.Connection,
    tabela: str,
    wiersz_id: int,
    wartosci: Mapping[str, SqlWartosc],
) -> None:
    """Uzupełnia kolumny z `dopinane`. Baza odrzuca drugą zmianę."""
    opis = _opis(tabela)
    _wymaga_transakcji(conn)
    obce = sorted(set(wartosci) - set(opis.dopinane))
    if obce:
        raise ValueError(f"Tabela {tabela}: kolumny {obce} nie są dopinane.")
    if not wartosci:
        return
    ustawienia = ", ".join(f"{_cytuj(kolumna)} = ?" for kolumna in wartosci)
    kursor = conn.execute(
        f"UPDATE {_cytuj(tabela)} SET {ustawienia} WHERE id = ?",
        (*wartosci.values(), wiersz_id),
    )
    if kursor.rowcount != 1:
        raise ValueError(f"Tabela {tabela}: brak wiersza {wiersz_id}.")


def _opis(tabela: str) -> OpisTabeli:
    opis = TABELE.get(tabela)
    if opis is None:
        raise ValueError(f"Tabela {tabela} nie ma opisu.")
    return opis


def _zatwierdzana(opis: OpisTabeli) -> bool:
    # Zatwierdzenie ma dokument i zapis z pozycjami. Zapis bez pozycji nie ma kolumny zatwierdzono.
    return opis.klasa is Klasa.DOKUMENT or (opis.klasa is Klasa.ZAPIS and bool(opis.pozycje))


def _wymaga_transakcji(conn: sqlite3.Connection) -> None:
    # Bez transakcji nagłówek i pozycje mogłyby zostać zapisane tylko po części.
    if not conn.in_transaction:
        raise RuntimeError("Zapis wymaga otwartej transakcji.")


def _cytuj(nazwa: str) -> str:
    # Nazwy idą do SQL, więc przechodzą przez wzór. Cudzysłów chroni słowa kluczowe, np. "do".
    if _NAZWA.fullmatch(nazwa) is None:
        raise ValueError(f"Nieprawidłowa nazwa w SQL: {nazwa!r}.")
    return f'"{nazwa}"'


def _sprawdz_naglowek(naglowek: Mapping[str, SqlWartosc]) -> None:
    zakazane = sorted(_NIE_KOPIUJE & set(naglowek))
    if zakazane:
        raise ValueError(f"Nagłówek storna nie podaje kolumn {zakazane}.")


def _z_utworzono(wartosci: Mapping[str, SqlWartosc], chwila: str) -> dict[str, SqlWartosc]:
    if "utworzono" in wartosci:
        raise ValueError("Kolumnę utworzono ustawia zapis.")
    return {**wartosci, "utworzono": chwila}


def _wstaw(conn: sqlite3.Connection, tabela: str, wartosci: Mapping[str, SqlWartosc]) -> int:
    kolumny = ", ".join(_cytuj(kolumna) for kolumna in wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    kursor = conn.execute(
        f"INSERT INTO {_cytuj(tabela)} ({kolumny}) VALUES ({znaki})",
        tuple(wartosci.values()),
    )
    if kursor.lastrowid is None:
        raise RuntimeError(f"Wstawienie do {tabela} nie zwróciło numeru wiersza.")
    return kursor.lastrowid


def _wstaw_pozycje(
    conn: sqlite3.Connection,
    tabela: str,
    opis: OpisTabeli,
    zapis_id: int,
    pozycje: Mapping[str, Sequence[Mapping[str, SqlWartosc]]],
    chwila: str,
) -> None:
    znane = {poz.tabela: poz for poz in opis.pozycje}
    for nazwa, wiersze in pozycje.items():
        poz = znane.get(nazwa)
        if poz is None:
            raise ValueError(f"Tabela {tabela} nie ma pozycji {nazwa}.")
        for wiersz in wiersze:
            _wstaw(conn, nazwa, _z_utworzono({**wiersz, poz.klucz: zapis_id}, chwila))


def _zatwierdz(conn: sqlite3.Connection, tabela: str, wiersz_id: int, chwila: str) -> None:
    conn.execute(
        f"UPDATE {_cytuj(tabela)} SET zatwierdzono = ? WHERE id = ?",
        (chwila, wiersz_id),
    )


def _wiersz(conn: sqlite3.Connection, tabela: str, wiersz_id: int) -> dict[str, SqlWartosc]:
    kursor = conn.execute(f"SELECT * FROM {_cytuj(tabela)} WHERE id = ?", (wiersz_id,))
    wiersz = kursor.fetchone()
    if wiersz is None:
        raise ValueError(f"Tabela {tabela}: brak wiersza {wiersz_id}.")
    nazwy = [str(opis[0]) for opis in kursor.description]
    return dict(zip(nazwy, wiersz, strict=True))


def _wiersze(
    conn: sqlite3.Connection, tabela: str, kolumna: str, wartosc: int
) -> list[dict[str, SqlWartosc]]:
    kursor = conn.execute(
        f"SELECT * FROM {_cytuj(tabela)} WHERE {_cytuj(kolumna)} = ? ORDER BY id",
        (wartosc,),
    )
    nazwy = [str(opis[0]) for opis in kursor.description]
    return [dict(zip(nazwy, wiersz, strict=True)) for wiersz in kursor.fetchall()]


def _odwroc(kolumna: str, wartosc: SqlWartosc) -> SqlWartosc:
    """Zmienia znak kwoty w groszach i w walucie. Pozostałe wartości zostają bez zmian."""
    if wartosc is None:
        return None
    if kolumna.endswith("_gr"):
        if not isinstance(wartosc, int):
            raise ValueError(f"Kolumna {kolumna} nie jest kwotą w groszach.")
        return -wartosc
    if kolumna.endswith("_wal"):
        if not isinstance(wartosc, str):
            raise ValueError(f"Kolumna {kolumna} nie jest kwotą w walucie.")
        kwota = Decimal(wartosc)
        # Zero zostaje z oryginalnym zapisem, żeby storno nie dodało znaku do zera.
        return wartosc if kwota == 0 else str(-kwota)
    return wartosc
