"""Przychody płatnika za wiersze PIT-8AR: zapis i odczyt kwot z tabeli `pit8ar_przychod`, oraz
odczyt pozycji zatwierdzonych list płac, z których idzie wiersz 6 (ryczałt zlecenia).

Moduł tylko czyta i zapisuje kwoty. Nie liczy podatku (`podatki.pit8ar`) i nie decyduje,
które wiersze są obsługiwane (`podatki.pit8ar.WIERSZE`) ani czy pozycja idzie ryczałtem
(`place.kartoteka.pozycja_idzie_ryczaltem`); to robi usługa `uslugi.place`.
Kwota trzymana jest jako tekst z dwoma miejscami po przecinku, więc odczyt daje ten sam
`Decimal`, który zapisano."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


def zapisz_przychod(
    conn: sqlite3.Connection, rok: int, wiersz: int, miesiac: int, kwota: Decimal
) -> None:
    """Wpisuje kwotę przychodu za wiersz i miesiąc; ponowny zapis tego samego klucza ją zastępuje."""
    conn.execute(
        "INSERT INTO pit8ar_przychod (rok, wiersz, miesiac, kwota) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (rok, wiersz, miesiac) DO UPDATE SET kwota = excluded.kwota",
        (rok, wiersz, miesiac, f"{kwota:.2f}"),
    )


def usun_przychod(conn: sqlite3.Connection, rok: int, wiersz: int, miesiac: int) -> None:
    """Kasuje wpis za wiersz i miesiac. Brak wpisu to nic; usługa sprawdza, że wpis jest, zanim wywoła."""
    conn.execute(
        "DELETE FROM pit8ar_przychod WHERE rok = ? AND wiersz = ? AND miesiac = ?", (rok, wiersz, miesiac)
    )


def przychody_roku(conn: sqlite3.Connection, rok: int) -> dict[tuple[int, int], Decimal]:
    """Kwoty przychodu za rok według pary (wiersz, miesiąc); pusty słownik, gdy nic nie wpisano."""
    wiersze = conn.execute(
        "SELECT wiersz, miesiac, kwota FROM pit8ar_przychod WHERE rok = ? ORDER BY wiersz, miesiac",
        (rok,),
    ).fetchall()
    return {(w[0], w[1]): Decimal(w[2]) for w in wiersze}


@dataclass(frozen=True)
class PozycjaWyplaty:
    """Pozycja zatwierdzonej listy: miesiąc należności, dzień wypłaty, rodzaj umowy i przychód (brutto).

    `brutto` zawiera świadczenia w naturze, bo tak zapisuje je lista (`place.obliczenia.wylicz`)."""

    miesiac_naleznosci: str
    data_wyplaty: date
    rodzaj: str
    brutto: Decimal
    ubezpieczony_id: int


def pozycje_zatwierdzone_roku(conn: sqlite3.Connection, rok: int) -> list[PozycjaWyplaty]:
    """Pozycje list ZATWIERDZONYCH z wypłatą w `rok`. Przychód powstaje w dniu wypłaty, więc
    wybór roku idzie po dacie wypłaty, a nie po miesiącu należności."""
    wiersze = conn.execute(
        "SELECT l.miesiac_naleznosci, l.data_wyplaty, u.rodzaj, p.brutto, u.ubezpieczony_id "
        "FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        "ORDER BY p.id",
        (str(rok),),
    ).fetchall()
    return [
        PozycjaWyplaty(
            miesiac_naleznosci=w[0],
            data_wyplaty=date.fromisoformat(w[1]),
            rodzaj=w[2],
            brutto=Decimal(w[3]),
            ubezpieczony_id=int(w[4]),
        )
        for w in wiersze
    ]


__all__ = ["PozycjaWyplaty", "pozycje_zatwierdzone_roku", "przychody_roku", "usun_przychod", "zapisz_przychod"]
