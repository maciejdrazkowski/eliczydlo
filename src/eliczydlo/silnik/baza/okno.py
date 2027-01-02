"""Okna: wartość obowiązująca od dnia do dnia, z obiema datami włącznie.

Nakładanie okien pilnują wyzwalacze wzorca 4 w bazie. Ten moduł wybiera okno na dzień
i przesuwa początek okna przy zmianie od dnia. Funkcje działają w transakcji, którą
otwiera wywołujący.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli, SqlWartosc
from eliczydlo.silnik.odmowa import Odmowa

# Okno bez końca ma w bazie NULL. Do porównań wstawiamy dzień tak odległy, że żadna
# data w programie go nie przekroczy.
_KONIEC_SWIATA = "9999-12-31"
_ZAMKNIECIE = "zamkniecie"


def na_dzien(
    conn: sqlite3.Connection,
    tabela: str,
    dzien: date,
    klucz: Mapping[str, SqlWartosc] = {},
) -> sqlite3.Row | None:
    """Okno obejmujące dzień dla danego klucza. Gdy żadne nie obejmuje dnia, to None."""
    _sprawdz_tabele(tabela, klucz)
    warunki, wartosci = _warunki_klucza(klucz)
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    kursor.execute(
        f'SELECT * FROM {_cytuj(tabela)} WHERE od <= ? AND COALESCE("do", ?) >= ?{warunki}',
        (dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat(), *wartosci),
    )
    wiersz: sqlite3.Row | None = kursor.fetchone()
    return wiersz


def zmien_od(
    conn: sqlite3.Connection,
    tabela: str,
    od: date,
    wartosci: Mapping[str, SqlWartosc],
    klucz: Mapping[str, SqlWartosc] = {},
    *,
    teraz: datetime,
) -> int:
    """Zmienia wartości od dnia `od` i zwraca numer okna, które od tego dnia obowiązuje.

    Okno zaczynające się `od` dostaje nowe wartości. Okno obejmujące dzień `od` przed
    zmianą kończy się dzień wcześniej, a nowe okno przejmuje jego koniec, żeby zmiana
    nie wydłużyła ani nie skróciła obowiązywania. Gdy nic nie obejmuje dnia `od`, nowe okno
    kończy się dzień przed najbliższym późniejszym. Późniejsze okno z innymi wartościami albo
    zamknięty okres odrzucają zmianę, zanim cokolwiek zostanie zapisane. Późniejsze okna z tymi
    samymi wartościami co okno obejmujące `od` są zapisem cofniętej zmiany i przejmuje je nowa.
    """
    opis = _sprawdz_tabele(tabela, klucz)
    zakazane = sorted({"od", "do", *opis.klucz_okna} & set(wartosci))
    if zakazane:
        raise ValueError(f"Tabela {tabela}: wartosci nie mogą zawierać {zakazane}.")
    if not wartosci:
        raise ValueError(f"Tabela {tabela}: zmiana okna wymaga wartości.")
    warunki, wartosci_klucza = _warunki_klucza(klucz)
    pozniejsze = _pozniejsze(conn, tabela, od, warunki, wartosci_klucza)
    _sprawdz_zamkniete_okresy(conn, opis, od)

    obecne = na_dzien(conn, tabela, od, klucz)
    chwila = chwila_utc(teraz)
    if obecne is None:
        # Nic nie obejmuje dnia `od`, więc nowe okno nie może zachodzić na późniejsze.
        do: str | None = None
        if pozniejsze:
            do = (date.fromisoformat(pozniejsze[0]["od"]) - timedelta(days=1)).isoformat()
        return _wstaw(conn, tabela, od, do, klucz, wartosci, chwila)
    if pozniejsze:
        if not _przejmuje_pozniejsze(obecne, pozniejsze, wartosci):
            raise _pozniejsze_odmowa(od)
        return _przejmij_pozniejsze(conn, tabela, od, obecne, pozniejsze, wartosci)
    wiersz_id: int = obecne["id"]
    if obecne["od"] == od.isoformat():
        _zmien_wartosci(conn, tabela, wiersz_id, wartosci)
        return wiersz_id
    conn.execute(
        f'UPDATE {_cytuj(tabela)} SET "do" = ? WHERE id = ?',
        ((od - timedelta(days=1)).isoformat(), wiersz_id),
    )
    return _wstaw(conn, tabela, od, obecne["do"], klucz, wartosci, chwila)


def _sprawdz_tabele(tabela: str, klucz: Mapping[str, SqlWartosc]) -> OpisTabeli:
    opis = TABELE.get(tabela)
    if opis is None or opis.klasa is not Klasa.OKNO:
        raise ValueError(f"Tabela {tabela} nie jest tabelą klasy OKNO.")
    # Klucz bez pełnego zestawu kolumn wybrałby złe okno bez żadnego błędu.
    if set(klucz) != set(opis.klucz_okna):
        raise ValueError(
            f"Tabela {tabela}: klucz {sorted(klucz)} nie zgadza się z klucz_okna "
            f"{list(opis.klucz_okna)}."
        )
    return opis


def _warunki_klucza(
    klucz: Mapping[str, SqlWartosc],
) -> tuple[str, tuple[SqlWartosc, ...]]:
    # `IS`, a nie `=`: wartość klucza bywa NULL, a dwa okna z NULL na tym kluczu nakładają się.
    pary = tuple(klucz.items())
    warunki = "".join(f" AND {_cytuj(nazwa)} IS ?" for nazwa, _ in pary)
    return warunki, tuple(wartosc for _, wartosc in pary)


def _pozniejsze(
    conn: sqlite3.Connection,
    tabela: str,
    od: date,
    warunki: str,
    wartosci_klucza: tuple[SqlWartosc, ...],
) -> list[sqlite3.Row]:
    """Okna zaczynające się po `od`, od najwcześniejszego."""
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    kursor.execute(
        f"SELECT * FROM {_cytuj(tabela)} WHERE od > ?{warunki} ORDER BY od",
        (od.isoformat(), *wartosci_klucza),
    )
    wiersze: list[sqlite3.Row] = kursor.fetchall()
    return wiersze


def _przejmuje_pozniejsze(
    obecne: sqlite3.Row,
    pozniejsze: list[sqlite3.Row],
    wartosci: Mapping[str, SqlWartosc],
) -> bool:
    """Czy zmiana może przejąć późniejsze okna: mają wartości okna obejmującego dzień i idą bez przerwy."""
    if any(wiersz[nazwa] != obecne[nazwa] for wiersz in pozniejsze for nazwa in wartosci):
        return False
    poprzedni_do: str | None = obecne["do"]
    for wiersz in pozniejsze:
        if poprzedni_do is None:
            return False
        if date.fromisoformat(poprzedni_do) + timedelta(days=1) != date.fromisoformat(wiersz["od"]):
            return False
        poprzedni_do = wiersz["do"]
    return True


def _przejmij_pozniejsze(
    conn: sqlite3.Connection,
    tabela: str,
    od: date,
    obecne: sqlite3.Row,
    pozniejsze: list[sqlite3.Row],
    wartosci: Mapping[str, SqlWartosc],
) -> int:
    """Zmiana przejmuje ciąg późniejszych okien cofniętej zmiany: od `od` do ich końca mają nowe wartości."""
    wiersz_id: int
    if obecne["od"] == od.isoformat():
        _zmien_wartosci(conn, tabela, obecne["id"], wartosci)
        wiersz_id = obecne["id"]
        reszta = pozniejsze
    else:
        conn.execute(
            f'UPDATE {_cytuj(tabela)} SET "do" = ? WHERE id = ?',
            ((od - timedelta(days=1)).isoformat(), obecne["id"]),
        )
        wiersz_id = pozniejsze[0]["id"]
        _zmien_wartosci(conn, tabela, wiersz_id, {"od": od.isoformat(), **wartosci})
        reszta = pozniejsze[1:]
    for wiersz in reszta:
        _zmien_wartosci(conn, tabela, wiersz["id"], wartosci)
    return wiersz_id


def _pozniejsze_odmowa(od: date) -> Odmowa:
    return Odmowa(
        kod="baza.okno_pozniejsze",
        komunikat=(
            f"Istnieje okno zaczynające się po {od:%d.%m.%Y}, więc zmiany nie da się"
            " wstawić."
        ),
        co_dalej="Najpierw popraw późniejsze okno, a potem zmień wcześniejszy dzień.",
    )


def _sprawdz_zamkniete_okresy(conn: sqlite3.Connection, opis: OpisTabeli, od: date) -> None:
    if not opis.ksiegi:
        return
    znaki = ", ".join("?" for _ in opis.ksiegi)
    # Zamknięcie działa, dopóki nie zostało cofnięte. Sortowanie po końcu
    # bierze najpóźniejsze blokujące zamknięcie, więc podpowiedź dnia zmiany
    # odblokuje wszystkie.
    kursor = conn.execute(
        f'SELECT z.ksiega, z."do" FROM {_ZAMKNIECIE} z WHERE z.ksiega IN ({znaki})'
        ' AND z.cofa_id IS NULL AND ? <= z."do"'
        f' AND NOT EXISTS (SELECT 1 FROM {_ZAMKNIECIE} c WHERE c.cofa_id = z.id)'
        ' ORDER BY z."do" DESC LIMIT 1',
        (*opis.ksiegi, od.isoformat()),
    )
    blokada: tuple[str, str] | None = kursor.fetchone()
    if blokada is None:
        return
    ksiega, do = blokada
    koniec = date.fromisoformat(do)
    raise Odmowa(
        kod="baza.okno_w_zamknietym_okresie",
        komunikat=(
            f"Okres zamknięty w księdze {ksiega} sięga {koniec:%d.%m.%Y}, "
            f"a zmiana zaczyna się {od:%d.%m.%Y}."
        ),
        co_dalej=f"Ustaw dzień zmiany na {koniec + timedelta(days=1):%d.%m.%Y} albo później.",
    )


def _wstaw(
    conn: sqlite3.Connection,
    tabela: str,
    od: date,
    do: str | None,
    klucz: Mapping[str, SqlWartosc],
    wartosci: Mapping[str, SqlWartosc],
    chwila: str,
) -> int:
    kolumny: dict[str, SqlWartosc] = {
        "od": od.isoformat(),
        "do": do,
        "utworzono": chwila,
        **klucz,
        **wartosci,
    }
    nazwy = ", ".join(_cytuj(nazwa) for nazwa in kolumny)
    znaki = ", ".join("?" for _ in kolumny)
    kursor = conn.execute(
        f"INSERT INTO {_cytuj(tabela)} ({nazwy}) VALUES ({znaki})",
        tuple(kolumny.values()),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise RuntimeError(f"Wstawienie do {tabela} nie oddało numeru wiersza.")
    return wiersz_id


def _zmien_wartosci(
    conn: sqlite3.Connection,
    tabela: str,
    wiersz_id: int,
    wartosci: Mapping[str, SqlWartosc],
) -> None:
    ustawienia = ", ".join(f"{_cytuj(nazwa)} = ?" for nazwa in wartosci)
    conn.execute(
        f"UPDATE {_cytuj(tabela)} SET {ustawienia} WHERE id = ?",
        (*wartosci.values(), wiersz_id),
    )


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'
