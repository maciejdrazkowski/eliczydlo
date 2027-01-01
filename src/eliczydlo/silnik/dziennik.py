"""Dziennik zdarzeń: każdy skutek zapisu ma wpis w tej samej transakcji.

Wpis idzie w transakcji skutku, więc wycofany skutek nie zostawia wpisu. Czas
zapisujemy w UTC z milisekundami, a wczytujemy z powrotem jako czas świadomy strefy.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

_FORMAT_CZASU = "%Y-%m-%dT%H:%M:%S"
_KOLUMNY = "id, czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, osoba, wejscie, powod"

# Kolejność jak w `_KOLUMNY`. Typ wiersza jest jawny, bo sqlite3 nie zna kształtu kolumn.
_Wiersz = tuple[int, str, str, str, str, int, str | None, str | None, str | None, str, str | None]


@dataclass(frozen=True, slots=True)
class WpisDziennika:
    id: int
    czas: datetime
    id_polecenia: str
    operacja: str
    tabela: str
    wiersz_id: int
    przed_json: str | None
    po_json: str | None
    osoba: str | None
    wejscie: str
    powod: str | None


def _czas_zapisu(chwila: datetime) -> str:
    utc = chwila.astimezone(UTC)
    return f"{utc.strftime(_FORMAT_CZASU)}.{utc.microsecond // 1000:03d}Z"


def zapisz(
    k: Kontekst,
    operacja: str,
    tabela: str,
    wiersz_id: int,
    przed: object | None,
    po: object | None,
    *,
    powod: str | None = None,
) -> None:
    if k.id_polecenia is None:
        raise ValueError("zapis do dziennika bez id_polecenia to błąd programu: skutek nie ma numeru polecenia")
    wymagaj_aktywnej(k.conn, "silnik.dziennik.zapisz")
    czas = _czas_zapisu(k.zegar.teraz())
    k.conn.execute(
        "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
        "osoba, wejscie, powod, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            czas,
            k.id_polecenia,
            operacja,
            tabela,
            wiersz_id,
            None if przed is None else do_json(przed),
            None if po is None else do_json(po),
            k.wykonawca.osoba,
            k.wykonawca.wejscie.name,
            powod,
            czas,
        ),
    )


def wpisy_polecenia(conn: sqlite3.Connection, id_polecenia: str) -> tuple[WpisDziennika, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM dziennik_zdarzen WHERE id_polecenia = ? ORDER BY id",
        (id_polecenia,),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def wpisy_wiersza(conn: sqlite3.Connection, tabela: str, wiersz_id: int) -> tuple[WpisDziennika, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM dziennik_zdarzen WHERE tabela = ? AND wiersz_id = ? ORDER BY id",
        (tabela, wiersz_id),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def _wpis(wiersz: _Wiersz) -> WpisDziennika:
    (id_, czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, osoba, wejscie, powod) = wiersz
    return WpisDziennika(
        id=id_,
        czas=datetime.strptime(czas, f"{_FORMAT_CZASU}.%fZ").replace(tzinfo=UTC),
        id_polecenia=id_polecenia,
        operacja=operacja,
        tabela=tabela,
        wiersz_id=wiersz_id,
        przed_json=przed_json,
        po_json=po_json,
        osoba=osoba,
        wejscie=wejscie,
        powod=powod,
    )
