"""Zobowiązanie z pliku zeznania, który poszedł do urzędu (podstawa nadpłaty z korekty).

Przy każdym wygenerowaniu zeznania PIT-36L albo PIT-36 program zapisuje skrót pliku i jego podatek
należny (migracja 0305). Nadpłata z korekty (art. 81 § 2b Ordynacji podatkowej) to zobowiązanie
złożonego zeznania pomniejszone o zobowiązanie z korekty. Złożony plik program poznaje po
`zlozenie.sha256_pliku` z ostatniego złożenia. Bez pasującego zapisu nadpłaty się nie policzy
i korekta wymaga uzasadnienia, tak jak przy JPK (`jpk.dane.nadplata_korekty`)."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from eliczydlo.zlozenia import model as zlozenia_model

#: Rodzaje zeznań z plikiem w tym zapisie, z warunkiem złożenia z `zlozenia.model`.
_WARUNKI = {
    "PIT-36L": zlozenia_model.WARUNEK_PIT36L,
    "PIT-36": zlozenia_model.WARUNEK_PIT36,
}


def zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    rok: int,
    cel_zlozenia: int,
    sha256: str,
    zobowiazanie: Decimal,
) -> None:
    """Zapisuje skrót wygenerowanego pliku i jego podatek należny. Ten sam plik (ten sam skrót)
    daje ten sam wiersz, więc ponowne wygenerowanie nie dopisuje drugiego."""
    if rodzaj not in _WARUNKI:
        raise ValueError(f"zeznanie {rodzaj!r} nie ma zapisu zobowiązania")
    conn.execute(
        "INSERT OR IGNORE INTO zeznanie_pit_plik (rodzaj, rok, cel_zlozenia, sha256, zobowiazanie) "
        "VALUES (?, ?, ?, ?, ?)",
        (rodzaj, rok, cel_zlozenia, sha256, str(zobowiazanie)),
    )


def zobowiazanie_zlozonego(conn: sqlite3.Connection, *, rodzaj: str, rok: int) -> Decimal | None:
    """Podatek należny z pliku ostatnio złożonego za `rok`, albo None, gdy program go nie zna."""
    if rodzaj not in _WARUNKI:
        raise ValueError(f"zeznanie {rodzaj!r} nie ma zapisu zobowiązania")
    sha256 = zlozenia_model.sha256_ostatniego_zlozenia(conn, _WARUNKI[rodzaj], str(rok))
    if sha256 is None:
        return None
    wiersz = conn.execute(
        "SELECT zobowiazanie FROM zeznanie_pit_plik WHERE rodzaj = ? AND rok = ? AND sha256 = ?",
        (rodzaj, rok, sha256),
    ).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


def nadplata_z_korekty(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int, zobowiazanie_korekty: Decimal
) -> Decimal | None:
    """Nadpłata z korekty: zobowiązanie złożonego zeznania minus zobowiązanie korekty, najmniej zero.
    None, gdy zobowiązania złożonego nie da się ustalić."""
    zlozone = zobowiazanie_zlozonego(conn, rodzaj=rodzaj, rok=rok)
    if zlozone is None:
        return None
    return max(zlozone - zobowiazanie_korekty, Decimal("0"))
