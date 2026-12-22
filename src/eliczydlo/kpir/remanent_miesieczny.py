"""Remanent na koniec miesiąca (art. 44 ust. 2 ustawy o PIT).

Podatnik, który na koniec miesiąca sporządza remanent, ustala dochód tego miesiąca wg art. 24 ust. 2:
różnica między remanentem końcowym a początkowym wchodzi do dochodu miesiąca, na którego koniec
zapisano remanent. Tę różnicę podaje `korekta_remanentowa_miesiaca`. Zaliczka miesięczna
(`podatki.deklaracja.wylicz_narastajaco`) i podstawa składki zdrowotnej (`dochod_podstawy_skladki`,
art. 81 ust. 2c pkt 5 ustawy o świadczeniach opieki zdrowotnej) czytają ją z tego samego miejsca.

Łańcuch różnic w roku: remanent początkowy roku, potem stany zapisane w kolejności miesięcy. Każdy stan
odnosi się do poprzedniego w roku, a pierwszy do początkowego. Suma różnic roku równa się
`koncowy - poczatkowy`, więc remanent roczny na 31.12 (tabela `remanent`, typ `koncowy`) nie liczy się
dwa razy: zaliczka grudnia dostaje ją przez ten łańcuch, a zeznanie roczne czyta tę samą różnicę wprost
(`kpir.zamkniecie_roku.dochod_roczny`) i nie dodaje do niej niczego z miesięcy.

Grudzień nie ma remanentu miesięcznego: koniec roku wpisuje się wyłącznie jako remanent roczny.
Brak zapisanego stanu w roku daje różnicę zero, czyli wynik taki jak przed tym modułem.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KpirError
from eliczydlo.core import db, dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku


def _zapisane_stany(conn: sqlite3.Connection, rok: int) -> dict[str, Decimal]:
    """Stany remanentu na koniec miesiąca roku `rok`, posortowane po miesiącu.

    Zawiera zapisane remanenty miesięczne oraz remanent końcowy roczny w miesiącu swojej daty.
    Remanent końcowy musi być ostatnim stanem roku: miesięczny stan w tym samym albo późniejszym
    miesiącu to sprzeczność, którą program odmawia zamiast ją rozstrzygać."""
    stany: dict[str, Decimal] = {
        miesiac: Decimal(wartosc)
        for miesiac, wartosc in conn.execute(
            "SELECT miesiac, wartosc FROM remanent_miesieczny WHERE miesiac LIKE ? ORDER BY miesiac",
            (f"{rok:04d}-%",),
        ).fetchall()
    }
    koncowy = conn.execute(
        "SELECT data, wartosc FROM remanent WHERE rok = ? AND typ = 'koncowy'", (rok,)
    ).fetchone()
    if koncowy is not None:
        miesiac_koncowego = koncowy[0][:7]
        for miesiac in stany:
            if miesiac >= miesiac_koncowego:
                raise KpirError(
                    f"Remanent na koniec {miesiac} jest zapisany po remanencie końcowym roku {rok} "
                    f"(na {koncowy[0]}) albo na tym samym miesiącu. Remanent końcowy kończy łańcuch "
                    f"stanów roku, więc ten wpis trzeba wycofać: `kpir remanent-miesieczny-wycofaj "
                    f"--miesiac {miesiac} --potwierdzam`.",
                    kod="kpir.remanent_po_koncowym",
                )
        stany[miesiac_koncowego] = Decimal(koncowy[1])
    return dict(sorted(stany.items()))


def roznice_remanentowe_roku(conn: sqlite3.Connection, rok: int) -> dict[str, Decimal]:
    """Różnica remanentowa każdego miesiąca roku z zapisanym stanem, do dochodu tego miesiąca.

    Pusty wynik znaczy brak zapisanych stanów w roku. Stan bez remanentu początkowego roku
    odmawia: różnicy nie da się policzyć, a program nie zakłada zera."""
    stany = _zapisane_stany(conn, rok)
    if not stany:
        return {}
    poczatkowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy")
    if poczatkowy is None:
        raise KpirError(
            f"Jest zapisany remanent na koniec miesiąca w roku {rok}, a brak remanentu początkowego "
            f"tego roku. Bez niego nie ma różnicy remanentowej: zapisz remanent początkowy "
            f"(`kpir remanent --rok {rok}`).",
            kod="kpir.remanent_wymagany",
        )
    roznice: dict[str, Decimal] = {}
    poprzedni = poczatkowy
    for miesiac, stan in stany.items():
        roznice[miesiac] = stan - poprzedni
        poprzedni = stan
    return roznice


def korekta_remanentowa_miesiaca(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    """Różnica remanentowa (art. 24 ust. 2 ustawy o PIT) wchodząca do dochodu `miesiac`, RRRR-MM.

    Zero, gdy miesiąc nie ma zapisanego stanu. Dodatnia, gdy zapas wzrósł; ujemna, gdy spadł."""
    kpir_model.wymagaj_format_miesiaca(miesiac)
    return roznice_remanentowe_roku(conn, int(miesiac[:4])).get(miesiac, Decimal("0"))


def _pozniejszy_zamkniety_miesiac(conn: sqlite3.Connection, miesiac: str) -> str | None:
    """Pierwszy zamknięty miesiąc roku po `miesiac` albo `None`. Zapis i wycofanie zmieniają różnicę
    tego miesiąca i każdego następnego, więc zamknięty miesiąc po nim nie może zostać przeliczony po cichu."""
    row = conn.execute(
        "SELECT okres FROM zamkniecie_miesiaca WHERE okres > ? AND okres LIKE ? ORDER BY okres LIMIT 1",
        (miesiac, f"{miesiac[:4]}-%"),
    ).fetchone()
    return None if row is None else row[0]


def zapisane_miesiace(conn: sqlite3.Connection, rok: int) -> list[tuple[str, str]]:
    """Zapisane remanenty miesięczne roku jako `(miesiąc, wartość)`, po miesiącu, do wyświetlenia."""
    return [
        (miesiac, wartosc)
        for miesiac, wartosc in conn.execute(
            "SELECT miesiac, wartosc FROM remanent_miesieczny WHERE miesiac LIKE ? ORDER BY miesiac",
            (f"{rok:04d}-%",),
        ).fetchall()
    ]


def wycofaj_remanent_miesieczny(conn: sqlite3.Connection, *, miesiac: str) -> Decimal:
    """Wycofuje zapisany remanent miesięczny na koniec `miesiac` (RRRR-MM) i zwraca jego wartość.

    Usuwa wiersz w transakcji i zapisuje wartość sprzed usunięcia w dzienniku (`dane_przed`), jak
    `czynnosci_cywilnoprawne.wycofaj`. Różnice roku liczą się od poprzedniego stanu, więc po wycofaniu
    łańcuch przelicza się sam, a poprawny wpis zapisuje się ponownie. Odmawia: nieprawidłowy miesiąc,
    miesiąc zamknięty, rok zamknięty, zamknięty miesiąc po nim, brak takiego wpisu."""
    kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)
    rok = int(miesiac[:4])
    if kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok):
        raise KpirError(
            f"Rok {rok} jest zamknięty: remanentu nie wycofuje się po zamknięciu roku.",
            kod="kpir.rok_zamkniety",
        )
    pozniejszy = _pozniejszy_zamkniety_miesiac(conn, miesiac)
    if pozniejszy is not None:
        raise KpirError(
            f"Miesiąc {pozniejszy} jest zamknięty: wycofanie remanentu na koniec {miesiac} zmieniłoby jego dochód, "
            "więc program odmawia.",
            kod="kpir.miesiac_zamkniety",
        )
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, wartosc, data FROM remanent_miesieczny WHERE miesiac = ?", (miesiac,)
        ).fetchone()
        if wiersz is None:
            raise KpirError(
                f"Nie ma zapisanego remanentu na koniec {miesiac}, więc nie ma czego wycofać. "
                "Listę zapisanych podaje `kpir remanent-miesieczny --rok`.",
                kod="kpir.remanent_miesieczny_brak",
            )
        wartosc = Decimal(wiersz[1])
        conn.execute("DELETE FROM remanent_miesieczny WHERE id = ?", (wiersz[0],))
        dziennik.zapisz(
            conn,
            operacja="remanent_miesieczny_wycofanie",
            encja="remanent_miesieczny",
            dane_przed={"miesiac": miesiac, "data": wiersz[2], "wartosc": wiersz[1]},
            encja_id=wiersz[0],
        )
    return wartosc


def zapisz_remanent_miesieczny(conn: sqlite3.Connection, *, miesiac: str, wartosc: Decimal) -> int:
    """Zapisuje remanent na koniec `miesiac` (RRRR-MM) i zwraca id wiersza.

    Odmawia: nieprawidłowy miesiąc, miesiąc zamknięty, rok zamknięty, grudzień (koniec roku to
    remanent roczny), brak remanentu początkowego roku, ujemną wartość, zapis drugi raz na ten sam
    miesiąc oraz miesiąc na tym albo po remanencie końcowym roku. Każdy zapis idzie do dziennika."""
    kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)
    rok = int(miesiac[:4])
    numer_miesiaca = int(miesiac[5:7])
    if numer_miesiaca == 12:
        raise KpirError(
            f"Remanent na koniec grudnia {rok} to remanent roczny na 31.12 (`kpir remanent-koncowy`), "
            "nie miesięczny.",
            kod="kpir.remanent_miesieczny_grudzien",
        )
    if kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok):
        raise KpirError(
            f"Rok {rok} jest zamknięty: remanentu nie zapisuje się po zamknięciu roku.",
            kod="kpir.rok_zamkniety",
        )
    if wartosc < 0:
        raise KpirError("Wartość remanentu nie może być ujemna.", kod="kpir.remanent_ujemny")
    data_konca = date(rok, numer_miesiaca, calendar.monthrange(rok, numer_miesiaca)[1])
    with transakcja(conn):
        if kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy") is None:
            raise KpirError(
                f"Brak remanentu początkowego dla roku {rok} — najpierw zapisz go "
                f"(`kpir remanent --rok {rok}`).",
                kod="kpir.remanent_wymagany",
            )
        koncowy = conn.execute(
            "SELECT data FROM remanent WHERE rok = ? AND typ = 'koncowy'", (rok,)
        ).fetchone()
        if koncowy is not None and miesiac >= koncowy[0][:7]:
            raise KpirError(
                f"Remanent końcowy roku {rok} jest na {koncowy[0]}, więc remanent na koniec {miesiac} "
                "może być tylko przed nim: stany miesięczne roku muszą wyprzedzać remanent końcowy.",
                kod="kpir.remanent_po_koncowym",
            )
        if miesiac in _zapisane_stany(conn, rok):
            raise KpirError(
                f"Remanent na koniec {miesiac} jest już zapisany. Program nie zmienia zapisanego stanu: "
                f"błędny wpis wycofaj (`kpir remanent-miesieczny-wycofaj --miesiac {miesiac} --potwierdzam`) "
                "i zapisz go ponownie.",
                kod="kpir.remanent_miesieczny_zapisany",
            )
        pozniejszy = _pozniejszy_zamkniety_miesiac(conn, miesiac)
        if pozniejszy is not None:
            raise KpirError(
                f"Miesiąc {pozniejszy} jest zamknięty: remanent na koniec {miesiac} zmieniłby jego dochód, "
                "więc program odmawia.",
                kod="kpir.miesiac_zamkniety",
            )
        cur = conn.execute(
            "INSERT INTO remanent_miesieczny (miesiac, wartosc, data) VALUES (?, ?, ?)",
            (miesiac, str(wartosc), data_konca.isoformat()),
        )
        remanent_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="remanent_miesieczny",
            encja="remanent_miesieczny",
            dane_po={"miesiac": miesiac, "data": data_konca.isoformat(), "wartosc": str(wartosc)},
        )
    return remanent_id
