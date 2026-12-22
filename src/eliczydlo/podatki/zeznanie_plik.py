"""Zobowiązanie z pliku zeznania, który poszedł do urzędu (podstawa nadpłaty z korekty i należności z zeznania).

Przy każdym wygenerowaniu zeznania PIT-36L albo PIT-36 program zapisuje skrót pliku, jego podatek należny
(migracja 0305) i sumę zaliczek, których podatnik nie wpłacał: pobrane przez płatników z PIT-11 i zaliczkę małżonka
we wspólnym rozliczeniu (migracja 0483). Nadpłata z korekty (art. 81 § 2b Ordynacji podatkowej) to zobowiązanie
złożonego zeznania pomniejszone o zobowiązanie z korekty. Złożony plik program poznaje po
`zlozenie.sha256_pliku` z ostatniego złożenia. Bez pasującego zapisu nadpłaty się nie policzy
i korekta wymaga uzasadnienia, tak jak przy JPK (`jpk.dane.nadplata_korekty`).

Należność z zeznania (art. 45 ust. 4 pkt 1 ustawy o PIT) to podatek minus WSZYSTKIE zaliczki, także płatników i
małżonka, więc obie wartości czyta się razem."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.zlozenia import model as zlozenia_model

#: Rodzaje zeznań z plikiem w tym zapisie, z warunkiem złożenia z `zlozenia.model`.
_WARUNKI = {
    "PIT-36L": zlozenia_model.WARUNEK_PIT36L,
    "PIT-36": zlozenia_model.WARUNEK_PIT36,
}


@dataclass(frozen=True)
class ZobowiazanieZlozonego:
    """Podatek z pliku ostatnio złożonego zeznania i suma zaliczek nie wpłacanych przez podatnika.

    `zaliczki_nie_przez_podatnika` to `None` dla pliku zapisanego przed migracją 0483: program nie wie, czy
    zeznanie miało PIT-11 albo małżonka, więc nie podaje zera. Należność z takiego pliku nie jest liczona."""

    podatek: Decimal
    zaliczki_nie_przez_podatnika: Decimal | None


def zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    rok: int,
    cel_zlozenia: int,
    sha256: str,
    zobowiazanie: Decimal,
    zaliczki_nie_przez_podatnika: Decimal,
) -> None:
    """Zapisuje skrót wygenerowanego pliku, jego podatek należny i sumę zaliczek nie wpłacanych przez podatnika.
    Ten sam plik (ten sam skrót) daje ten sam wiersz, więc ponowne wygenerowanie nie dopisuje drugiego. Uzupełnia tylko
    brakującą sumę zaliczek w wierszu sprzed migracji 0483."""
    if rodzaj not in _WARUNKI:
        raise ValueError(f"zeznanie {rodzaj!r} nie ma zapisu zobowiązania")
    conn.execute(
        "INSERT INTO zeznanie_pit_plik "
        "(rodzaj, rok, cel_zlozenia, sha256, zobowiazanie, zaliczki_nie_przez_podatnika) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (rodzaj, rok, sha256) DO UPDATE SET "
        "zaliczki_nie_przez_podatnika = excluded.zaliczki_nie_przez_podatnika "
        "WHERE zeznanie_pit_plik.zaliczki_nie_przez_podatnika IS NULL",
        (rodzaj, rok, cel_zlozenia, sha256, str(zobowiazanie), str(zaliczki_nie_przez_podatnika)),
    )


def zobowiazanie_zlozonego(conn: sqlite3.Connection, *, rodzaj: str, rok: int) -> ZobowiazanieZlozonego | None:
    """Podatek i zaliczki nie wpłacane przez podatnika z pliku ostatnio złożonego za `rok`, albo None, gdy
    program go nie zna."""
    if rodzaj not in _WARUNKI:
        raise ValueError(f"zeznanie {rodzaj!r} nie ma zapisu zobowiązania")
    sha256 = zlozenia_model.sha256_ostatniego_zlozenia(conn, _WARUNKI[rodzaj], str(rok))
    if sha256 is None:
        return None
    wiersz = conn.execute(
        "SELECT zobowiazanie, zaliczki_nie_przez_podatnika FROM zeznanie_pit_plik "
        "WHERE rodzaj = ? AND rok = ? AND sha256 = ?",
        (rodzaj, rok, sha256),
    ).fetchone()
    if wiersz is None:
        return None
    zaliczki = None if wiersz[1] is None else Decimal(wiersz[1])
    return ZobowiazanieZlozonego(podatek=Decimal(wiersz[0]), zaliczki_nie_przez_podatnika=zaliczki)


def nadplata_z_korekty(
    conn: sqlite3.Connection, *, rodzaj: str, rok: int, zobowiazanie_korekty: Decimal
) -> Decimal | None:
    """Nadpłata z korekty: zobowiązanie złożonego zeznania minus zobowiązanie korekty, najmniej zero.
    None, gdy zobowiązania złożonego nie da się ustalić."""
    zlozone = zobowiazanie_zlozonego(conn, rodzaj=rodzaj, rok=rok)
    if zlozone is None:
        return None
    return max(zlozone.podatek - zobowiazanie_korekty, Decimal("0"))
