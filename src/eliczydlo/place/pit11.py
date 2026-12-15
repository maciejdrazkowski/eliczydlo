"""Dane bazodanowe PIT-11 płatnika: adres podatnika, sumy z list płac roku,
rejestr wydanych informacji (migracja 0076).

Funkcje tu tylko czytają i zapisują wiersze. Składanie wzoru i kwoty
sumuje `podatki.pit11` i `uslugi.place`; sumy liczone są w Pythonie na
`Decimal`, bo `SUM()` w SQLite zamienia teksty na liczby binarne.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.podatki.pit11 import Adres


@dataclass(frozen=True)
class PozycjaRoku:
    """Pozycja zatwierdzonej listy wypłaconej w roku, z kwotami do PIT-11."""

    ubezpieczony_id: int
    rodzaj: str
    brutto: Decimal
    #: Zasiłek płatnika (przychód z innych źródeł, art. 20 ust. 2 ustawy o PIT), 0 gdy brak.
    zasilek_platnika: Decimal
    #: Wpłata PPK pracodawcy (przychód pracownika, art. 12 ust. 1 ustawy o PIT), 0 gdy brak.
    ppk_pracodawcy: Decimal
    kup: Decimal
    skladki_spoleczne: Decimal
    zdrowotna: Decimal
    zaliczka: int


@dataclass(frozen=True)
class AdresOsoby:
    adres: Adres | None
    kod_urzedu: str | None


def zapisz_adres(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    adres: Adres,
    kod_urzedu: str,
) -> None:
    conn.execute(
        "UPDATE ubezpieczony SET adres_wojewodztwo = ?, adres_powiat = ?, adres_gmina = ?, "
        "adres_miejscowosc = ?, adres_ulica = ?, adres_nr_domu = ?, adres_nr_lokalu = ?, "
        "adres_kod_pocztowy = ?, kod_urzedu_skarbowego = ? WHERE id = ?",
        (
            adres.wojewodztwo,
            adres.powiat,
            adres.gmina,
            adres.miejscowosc,
            adres.ulica,
            adres.nr_domu,
            adres.nr_lokalu,
            adres.kod_pocztowy,
            kod_urzedu,
            ubezpieczony_id,
        ),
    )


def adres_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> AdresOsoby:
    """Adres i kod urzędu; `None` w polu, którego właściciel jeszcze nie wpisał."""
    w = conn.execute(
        "SELECT adres_wojewodztwo, adres_powiat, adres_gmina, adres_miejscowosc, "
        "adres_ulica, adres_nr_domu, adres_nr_lokalu, adres_kod_pocztowy, "
        "kod_urzedu_skarbowego FROM ubezpieczony WHERE id = ?",
        (ubezpieczony_id,),
    ).fetchone()
    if w is None or w[3] is None or w[7] is None:
        return AdresOsoby(adres=None, kod_urzedu=None if w is None else w[8])
    adres = Adres(
        miejscowosc=w[3],
        kod_pocztowy=w[7],
        wojewodztwo=w[0],
        powiat=w[1],
        gmina=w[2],
        ulica=w[4],
        nr_domu=w[5],
        nr_lokalu=w[6],
    )
    return AdresOsoby(adres=adres, kod_urzedu=w[8])


def dane_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> tuple[str, str, str] | None:
    """(imię, nazwisko, PESEL) osoby z kartoteki; PESEL idzie tylko do pliku PIT-11."""
    w = conn.execute(
        "SELECT imie, nazwisko, pesel FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)
    ).fetchone()
    return None if w is None else (w[0], w[1], w[2])


def pozycje_zatwierdzone_roku(conn: sqlite3.Connection, rok: int) -> list[PozycjaRoku]:
    """Pozycje list ZATWIERDZONYCH z wypłatą w `rok` (przychód powstaje w dniu wypłaty)."""
    wiersze = conn.execute(
        "SELECT u.ubezpieczony_id, u.rodzaj, p.brutto, p.zasilek_platnika, p.ppk_pracodawcy, p.kup, "
        "p.emerytalne_ubezpieczonego, p.rentowe_ubezpieczonego, "
        "p.chorobowe_ubezpieczonego, p.zdrowotna, p.zaliczka "
        "FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        "ORDER BY u.ubezpieczony_id, p.id",
        (str(rok),),
    ).fetchall()
    return [
        PozycjaRoku(
            ubezpieczony_id=int(w[0]),
            rodzaj=w[1],
            brutto=Decimal(w[2]),
            zasilek_platnika=Decimal(w[3]),
            ppk_pracodawcy=Decimal(w[4]),
            kup=Decimal(w[5]),
            skladki_spoleczne=Decimal(w[6]) + Decimal(w[7]) + Decimal(w[8]),
            zdrowotna=Decimal(w[9]),
            zaliczka=int(Decimal(w[10])),
        )
        for w in wiersze
    ]


def informacja_wydana(conn: sqlite3.Connection, rok: int, ubezpieczony_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM informacja_pit11_wydana WHERE rok = ? AND ubezpieczony_id = ?",
            (rok, ubezpieczony_id),
        ).fetchone()
        is not None
    )


def zapisz_informacje_wydana(
    conn: sqlite3.Connection, rok: int, ubezpieczony_id: int, sha256: str
) -> int:
    kursor = conn.execute(
        "INSERT INTO informacja_pit11_wydana (rok, ubezpieczony_id, sha256) VALUES (?, ?, ?)",
        (rok, ubezpieczony_id, sha256),
    )
    return wymagany_lastrowid(kursor)
