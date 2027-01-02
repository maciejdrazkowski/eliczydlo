"""SQL historii zdarzeń: dziennik i wykonania, które się nie udały, w jednym zestawie wierszy.

Nieudany krok zostaje w `wykonanie_operacji`, bo transakcja wycofuje dziennik razem ze skutkiem.
Nieudaność wpisu dziennika zależy od nazwy operacji, więc usługa przekazuje ją jako reguły.
Dzięki temu liczniki i strony liczy baza, a Python nie przegląda całego dziennika.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

# Kolumny zestawu: id wpisu, czas, operacja, encja, id wiersza, wejście, osoba, powód, id polecenia,
# `przed_json`, `po_json`, `odmowa_json`, stan wykonania i wynik (`udane`, `nieudane`, `do_sprawdzenia`).
type Wiersz = tuple[
    int,
    str,
    str,
    str,
    int | None,
    str,
    str | None,
    str | None,
    str,
    str | None,
    str | None,
    str | None,
    str | None,
    str,
]


@dataclass(frozen=True, slots=True)
class RegulaNieudanej:
    """Wpis dziennika tej operacji jest nieudany. Z `pole` tylko wtedy, gdy `po` ma w nim tę wartość."""

    operacja: str
    pole: str | None
    wartosc: object


@dataclass(frozen=True, slots=True)
class Zawezenie:
    """Filtry zestawu. `od` jest włączone, `do` wyłączone, a puste pole nic nie zawęża."""

    od: str | None = None
    do: str | None = None
    encja: str | None = None
    operacja: str | None = None
    wejscie: str | None = None
    wynik: str | None = None


def operacje_dziennika(conn: sqlite3.Connection) -> tuple[str, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        "SELECT DISTINCT operacja FROM dziennik_zdarzen ORDER BY operacja"
    ).fetchall()
    return tuple(operacja for (operacja,) in wiersze)


def _dziennik(reguly: tuple[RegulaNieudanej, ...]) -> tuple[str, list[object]]:
    """Wpisy dziennika z wynikiem. Wynik liczy się w SQL, bo od niego zależą liczniki i strony."""
    warunki: list[str] = []
    parametry: list[object] = []
    for regula in reguly:
        if regula.pole is None:
            warunki.append("d.operacja = ?")
            parametry.append(regula.operacja)
        else:
            # CASE nie dopuszcza `json_extract` do tekstu, który nie jest JSON-em, bo zapytanie by się przerwało.
            warunki.append(
                "(d.operacja = ? AND CASE WHEN json_valid(d.po_json) THEN json_extract(d.po_json, ?) END = ?)"
            )
            parametry.extend((regula.operacja, f"$.{regula.pole}", regula.wartosc))
    warunek = " OR ".join(warunki) or "0"
    sql = (
        "SELECT d.id AS wpis_id, d.czas AS czas, d.operacja AS operacja, d.tabela AS encja, "
        "d.wiersz_id AS wiersz_id, d.wejscie AS wejscie, d.osoba AS osoba, d.powod AS powod, "
        "d.id_polecenia AS id_polecenia, d.przed_json AS przed_json, d.po_json AS po_json, "
        "NULL AS odmowa_json, NULL AS stan, "
        f"CASE WHEN {warunek} THEN 'nieudane' ELSE 'udane' END AS wynik "
        "FROM dziennik_zdarzen AS d"
    )
    return sql, parametry


def _zdarzenia(reguly: tuple[RegulaNieudanej, ...]) -> tuple[str, list[object]]:
    """Dziennik i wykonania odmowy, niepewne albo z błędem. Id wykonania jest ujemne, żeby nie zderzyło się z dziennikiem."""
    dziennik, parametry = _dziennik(reguly)
    sql = (
        f"{dziennik} UNION ALL "
        "SELECT -w.id, w.zakonczono, w.operacja, 'wykonanie_operacji', NULL, w.wejscie, w.osoba, NULL, "
        "w.id_polecenia, NULL, NULL, w.odmowa_json, w.stan, "
        "CASE WHEN w.stan = 'niepewne' THEN 'do_sprawdzenia' ELSE 'nieudane' END "
        "FROM wykonanie_operacji AS w WHERE w.stan IN ('odmowa', 'niepewne', 'blad')"
    )
    return sql, parametry


def _filtr(zawezenie: Zawezenie) -> tuple[str, list[object]]:
    warunki: list[str] = []
    parametry: list[object] = []
    if zawezenie.od is not None:
        warunki.append("z.czas >= ?")
        parametry.append(zawezenie.od)
    if zawezenie.do is not None:
        warunki.append("z.czas < ?")
        parametry.append(zawezenie.do)
    if zawezenie.encja is not None:
        warunki.append("z.encja = ?")
        parametry.append(zawezenie.encja)
    if zawezenie.operacja is not None:
        warunki.append("z.operacja = ?")
        parametry.append(zawezenie.operacja)
    if zawezenie.wejscie is not None:
        warunki.append("z.wejscie = ?")
        parametry.append(zawezenie.wejscie)
    if zawezenie.wynik is not None:
        warunki.append("z.wynik = ?")
        parametry.append(zawezenie.wynik)
    return (" WHERE " + " AND ".join(warunki)) if warunki else "", parametry


def liczniki(conn: sqlite3.Connection, zawezenie: Zawezenie, reguly: tuple[RegulaNieudanej, ...]) -> dict[str, int]:
    """Liczba zdarzeń w każdym wyniku, przy zawężeniu."""
    zdarzenia, parametry = _zdarzenia(reguly)
    where, parametry_filtra = _filtr(zawezenie)
    wiersze: list[tuple[str, int]] = conn.execute(
        f"SELECT z.wynik, COUNT(*) FROM ({zdarzenia}) AS z{where} GROUP BY z.wynik",
        [*parametry, *parametry_filtra],
    ).fetchall()
    return dict(wiersze)


def liczba(conn: sqlite3.Connection, zawezenie: Zawezenie, reguly: tuple[RegulaNieudanej, ...]) -> int:
    zdarzenia, parametry = _zdarzenia(reguly)
    where, parametry_filtra = _filtr(zawezenie)
    wynik: tuple[int] = conn.execute(
        f"SELECT COUNT(*) FROM ({zdarzenia}) AS z{where}",
        [*parametry, *parametry_filtra],
    ).fetchone()
    return wynik[0]


def wiersze(
    conn: sqlite3.Connection,
    zawezenie: Zawezenie,
    reguly: tuple[RegulaNieudanej, ...],
    *,
    limit: int,
    przesuniecie: int,
) -> list[Wiersz]:
    """Zdarzenia od najnowszego: czas malejąco, potem id malejąco. Ujemny limit znaczy brak limitu."""
    zdarzenia, parametry = _zdarzenia(reguly)
    where, parametry_filtra = _filtr(zawezenie)
    wynik: list[Wiersz] = conn.execute(
        f"SELECT * FROM ({zdarzenia}) AS z{where} ORDER BY z.czas DESC, z.wpis_id DESC LIMIT ? OFFSET ?",
        [*parametry, *parametry_filtra, limit, przesuniecie],
    ).fetchall()
    return wynik


def dziennik_wiersza(
    conn: sqlite3.Connection, tabela: str, wiersz_id: int, reguly: tuple[RegulaNieudanej, ...]
) -> list[Wiersz]:
    """Wpisy dziennika jednego wiersza od najnowszego. Czyta sam dziennik przez indeks `ix_dziennik_wiersz`."""
    dziennik, parametry = _dziennik(reguly)
    wynik: list[Wiersz] = conn.execute(
        f"{dziennik} WHERE d.tabela = ? AND d.wiersz_id = ? ORDER BY d.id DESC",
        [*parametry, tabela, wiersz_id],
    ).fetchall()
    return wynik
