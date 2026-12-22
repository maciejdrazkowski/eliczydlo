"""Dane bazodanowe PIT-11 płatnika: adres podatnika, sumy z list płac roku,
rejestr wydanych informacji (migracja 0076) i wnioski pracowników (migracja 0160).

Funkcje tu tylko czytają i zapisują wiersze. Składanie wzoru i kwoty
sumuje `podatki.pit11` i `uslugi.place`; sumy liczone są w Pythonie na
`Decimal`, bo `SUM()` w SQLite zamienia teksty na liczby binarne.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.place import obliczenia
from eliczydlo.place.lista import SQL_ZALICZKA_REZYDENTA, SQL_ZALICZKA_SKALI
from eliczydlo.podatki.pit11 import Adres


@dataclass(frozen=True)
class PozycjaRoku:
    """Pozycja zatwierdzonej listy wypłaconej w roku, z kwotami do PIT-11."""

    ubezpieczony_id: int
    #: Umowa, z której płynie pozycja.
    umowa_id: int
    #: Numer pozycji i miesiąc należności listy, żeby komunikat o braku podziału mógł ją wymienić.
    pozycja_id: int
    miesiac_naleznosci: str
    #: Rodzaj umowy z chwili naliczenia (migracja 0343); `None` w pozycji sprzed migracji, bez zgadywania z karty.
    rodzaj: str | None
    brutto: Decimal
    #: Zasiłek płatnika (przychód z innych źródeł, art. 20 ust. 2 ustawy o PIT), 0 gdy brak.
    zasilek_platnika: Decimal
    #: Przychód PPK z wpłat przekazanych w roku wypłaty (art. 12 ust. 1 i art. 11 ust. 1 ustawy o PIT), 0 gdy brak.
    ppk_przychod: Decimal
    #: Ten sam zasiłek rozbity na kody RSA (kod, kwota), tak jak nalicza go lista; suma daje `zasilek_platnika`.
    zasilki: tuple[tuple[str, Decimal], ...]
    kup: Decimal
    #: Brutto z praw autorskich (wzór P_34); 0 bez udziału.
    autorskie: Decimal
    #: KUP 50% z praw autorskich (wzór P_35), część `kup`; 0 bez udziału.
    kup_autorski: Decimal
    skladki_spoleczne: Decimal
    zdrowotna: Decimal
    zaliczka: int
    #: Część `zwolniony` przypadająca na zasiłek macierzyński z pkt 148 (wzór P_113); `None` przy wpisie bez podziału (sprzed 0267).
    zwolniony_zasilek_148: Decimal | None
    #: Część `zwolniony_152_154` przypadająca na zasiłek macierzyński z pkt 152–154 (wzór P_117); `None` jak wyżej.
    zwolniony_zasilek_152_154: Decimal | None
    #: Przychód zwolniony z art. 21 ust. 1 pkt 148 (wzór P_109), 0 gdy brak.
    zwolniony: Decimal = Decimal("0")
    #: Przychód zwolniony z art. 21 ust. 1 pkt 152–154 (wzór P_114), 0 gdy brak.
    zwolniony_152_154: Decimal = Decimal("0")
    #: Punkt z oświadczenia, z którego idzie `zwolniony_152_154`: `powrot_152`, `rodzina_153`, `emeryt_154`;
    #: `None`, gdy pozycja nie ma zwolnienia z tych punktów.
    rodzaj_152_154: str | None = None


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


def _kwota_podzialu(tekst: str | None) -> Decimal | None:
    """`None` to pozycja sprzed migracji 0267 bez podziału zwolnienia. Nie zamienia się jej na zero: zero
    udawałoby fakt, którego program nie zna."""
    return None if tekst is None else Decimal(tekst)


def pozycje_zatwierdzone_roku(conn: sqlite3.Connection, rok: int) -> list[PozycjaRoku]:
    """Pozycje list ZATWIERDZONYCH z wypłatą w `rok` (przychód powstaje w dniu wypłaty).

    Kolumny czytane są po nazwie (`sqlite3.Row`), więc dopisanie kolumny do SELECT nie przesuwa reszty.
    """
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    # Zlecenie, dzieło i powołanie z ryczałtem 12 % idą do PIT-8AR (art. 30 ust. 1 pkt 5a i ust. 8 ustawy o PIT): tych
    # przychodów nie łączy się z dochodami z art. 27, więc PIT-11 ich nie wykazuje. Flaga zapisana przy liczeniu.
    # Pozycja bez rodzaju zostaje bez względu na flagę (flagę sprzed zapisu rodzaju wypełniła karta): PIT-11 jej
    # osoby odmawia, zamiast pominąć kwotę po cichu.
    wiersze = kursor.execute(
        "SELECT p.id AS pozycja_id, l.miesiac_naleznosci AS miesiac, u.id AS umowa_id, u.ubezpieczony_id, "
        "p.rodzaj_umowy AS rodzaj, p.brutto, "
        "p.zasilek_platnika, "
        "p.ppk_przychod, p.kup, p.autorskie, p.kup_autorski, p.emerytalne_ubezpieczonego, p.rentowe_ubezpieczonego, "
        "p.chorobowe_ubezpieczonego, p.zdrowotna, p.zaliczka, p.zwolniony_art21, p.zwolniony_152_154, "
        "p.zwolniony_zasilek_148, p.zwolniony_zasilek_152_154, "
        "p.rodzaj_152_154 AS rodzaj_152_154, l.miesiac_naleznosci AS miesiac_naleznosci "
        "FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        f"AND ({SQL_ZALICZKA_SKALI} OR p.rodzaj_umowy IS NULL AND {SQL_ZALICZKA_REZYDENTA}) "
        "ORDER BY u.ubezpieczony_id, p.id",
        (str(rok),),
    ).fetchall()
    zasilki = _zasilki_pozycji(conn, rok)
    return [
        PozycjaRoku(
            ubezpieczony_id=int(w["ubezpieczony_id"]),
            umowa_id=int(w["umowa_id"]),
            pozycja_id=int(w["pozycja_id"]),
            miesiac_naleznosci=w["miesiac"],
            rodzaj=w["rodzaj"],
            brutto=Decimal(w["brutto"]),
            zasilek_platnika=Decimal(w["zasilek_platnika"]),
            ppk_przychod=Decimal(w["ppk_przychod"]),
            zasilki=zasilki.get(int(w["pozycja_id"]), ()),
            kup=Decimal(w["kup"]),
            autorskie=Decimal(w["autorskie"]),
            kup_autorski=Decimal(w["kup_autorski"]),
            skladki_spoleczne=obliczenia.skladki_od_czesci_opodatkowanej(
                Decimal(w["emerytalne_ubezpieczonego"])
                + Decimal(w["rentowe_ubezpieczonego"])
                + Decimal(w["chorobowe_ubezpieczonego"]),
                brutto=Decimal(w["brutto"]),
                zwolniony=Decimal(w["zwolniony_art21"]) + Decimal(w["zwolniony_152_154"]),
            ),
            zdrowotna=Decimal(w["zdrowotna"]),
            zaliczka=int(Decimal(w["zaliczka"])),
            zwolniony=Decimal(w["zwolniony_art21"]),
            zwolniony_152_154=Decimal(w["zwolniony_152_154"]),
            zwolniony_zasilek_148=_kwota_podzialu(w["zwolniony_zasilek_148"]),
            zwolniony_zasilek_152_154=_kwota_podzialu(w["zwolniony_zasilek_152_154"]),
            rodzaj_152_154=w["rodzaj_152_154"],
        )
        for w in wiersze
    ]


def _zasilki_pozycji(conn: sqlite3.Connection, rok: int) -> dict[int, tuple[tuple[str, Decimal], ...]]:
    """Zasiłki z kwotą przypisane do pozycji zatwierdzonych list roku, z kodem RSA.

    Zasiłek wchodzi do pozycji tak samo jak w `uslugi.place._zasilek_platnika_umowy`: ten
    sam pracownik i ten sam miesiąc należności, w pozycji, która go wypłaciła (druga lista za ten miesiąc
    ma zasiłek 0). Zasiłek bez kwoty (wypłacany przez ZUS) do listy nie wchodzi, więc tu też go nie ma."""
    wiersze = conn.execute(
        "SELECT p.id, z.kod_swiadczenia, z.kwota FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN nieobecnosc_zus_rsa AS z ON z.umowa_placowa_id = p.umowa_placowa_id "
        "AND z.miesiac_naleznosci = l.miesiac_naleznosci "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        "AND z.kwota IS NOT NULL AND CAST(p.zasilek_platnika AS REAL) > 0 ORDER BY p.id, z.id",
        (str(rok),),
    ).fetchall()
    grupy: dict[int, list[tuple[str, Decimal]]] = {}
    for pozycja_id, kod, kwota in wiersze:
        grupy.setdefault(int(pozycja_id), []).append((str(kod), Decimal(kwota)))
    return {pozycja: tuple(pary) for pozycja, pary in grupy.items()}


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


def skroty_wydanych(conn: sqlite3.Connection, rok: int, ubezpieczony_id: int) -> list[str]:
    """SHA-256 wystawionej informacji i jej korekt, w kolejności: numer w liście to numer korekty
    (0 to pierwsza informacja). Pusta lista, gdy informacji nie wystawiono."""
    wiersze = conn.execute(
        "SELECT sha256 FROM informacja_pit11_wydana WHERE rok = ? AND ubezpieczony_id = ?",
        (rok, ubezpieczony_id),
    ).fetchall()
    wiersze += conn.execute(
        "SELECT sha256 FROM korekta_pit11_wydana WHERE rok = ? AND ubezpieczony_id = ? ORDER BY numer",
        (rok, ubezpieczony_id),
    ).fetchall()
    return [str(w[0]) for w in wiersze]


def zapisz_korekte_wydana(
    conn: sqlite3.Connection, rok: int, ubezpieczony_id: int, numer: int, sha256: str
) -> int:
    kursor = conn.execute(
        "INSERT INTO korekta_pit11_wydana (rok, ubezpieczony_id, numer, sha256) VALUES (?, ?, ?, ?)",
        (rok, ubezpieczony_id, numer, sha256),
    )
    return wymagany_lastrowid(kursor)


def wniosek_osoby(conn: sqlite3.Connection, rok: int, ubezpieczony_id: int) -> date | None:
    """Data wniosku o PIT-11 za `rok` tej osoby, `None` gdy wniosku nie ma."""
    w = conn.execute(
        "SELECT data_wniosku FROM wniosek_pit11 WHERE rok = ? AND ubezpieczony_id = ?",
        (rok, ubezpieczony_id),
    ).fetchone()
    return None if w is None else date.fromisoformat(w[0])


def zapisz_wniosek(conn: sqlite3.Connection, rok: int, ubezpieczony_id: int, data_wniosku: date) -> int:
    kursor = conn.execute(
        "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) VALUES (?, ?, ?)",
        (rok, ubezpieczony_id, data_wniosku.isoformat()),
    )
    return wymagany_lastrowid(kursor)


def wnioski_bez_informacji(conn: sqlite3.Connection) -> list[date]:
    """Daty wniosków, na które informacja PIT-11 za ten rok jeszcze nie wyszła. Wniosek
    z wydaną informacją to zrealizowany obowiązek, więc nie ma już terminu w skrzynce."""
    wiersze = conn.execute(
        "SELECT w.data_wniosku FROM wniosek_pit11 w "
        "WHERE NOT EXISTS (SELECT 1 FROM informacja_pit11_wydana i "
        "WHERE i.rok = w.rok AND i.ubezpieczony_id = w.ubezpieczony_id) "
        "ORDER BY w.data_wniosku",
    ).fetchall()
    return [date.fromisoformat(w[0]) for w in wiersze]
