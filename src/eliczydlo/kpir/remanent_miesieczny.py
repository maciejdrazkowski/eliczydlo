"""Remanent na koniec miesiąca (art. 44 ust. 2 ustawy o PIT).

Podatnik, który na koniec miesiąca sporządza remanent, ustala dochód wg art. 24 ust. 2 ustawy o PIT
(art. 44 ust. 2): różnica między stanem na koniec miesiąca a remanentem początkowym roku wchodzi do
dochodu narastającego od początku roku, ale tylko wtedy, gdy na koniec tego miesiąca jest spis. Bez spisu
na koniec miesiąca różnica wynosi zero, więc spis z czerwca nie zostaje w dochodzie lipca. Wyjątkiem jest
remanent końcowy roku (tabela `remanent`, typ `koncowy`: spis na dzień likwidacji albo przekształcenia, a dla
grudnia remanent roczny na 31.12): od jego miesiąca różnica zostaje w dochodzie narastającym do końca roku.

`roznica_narastajaco` podaje tę wartość za miesiąc. `korekta_remanentowa_miesiaca` to przyrost tej wartości
względem poprzedniego miesiąca roku: suma przyrostów od stycznia równa się wartości narastającej, więc zaliczka miesięczna,
kwartalna i podstawa składki zdrowotnej (art. 81 ust. 2c pkt 5 ustawy o świadczeniach opieki zdrowotnej)
liczą ją raz. Ta sama funkcja czyta spółka cywilna (`podatki.wspolnicy.dochod_spolki_narastajaco`).
Zeznanie roczne czyta remanent roczny wprost (`kpir.zamkniecie_roku.dochod_roczny`).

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


def _remanent_koncowy(conn: sqlite3.Connection, rok: int) -> tuple[str, Decimal] | None:
    """Remanent końcowy roku jako `(data RRRR-MM-DD, wartość)` albo `None`, gdy go nie ma."""
    wiersz = conn.execute("SELECT data, wartosc FROM remanent WHERE rok = ? AND typ = 'koncowy'", (rok,)).fetchone()
    return None if wiersz is None else (wiersz[0], Decimal(wiersz[1]))


def _zapisane_stany(conn: sqlite3.Connection, rok: int) -> dict[str, Decimal]:
    """Stany remanentu na koniec miesiąca roku `rok`, posortowane po miesiącu.

    Zawiera zapisane remanenty miesięczne oraz remanent końcowy roczny w miesiącu swojej daty.
    Remanent końcowy musi być ostatnim stanem roku: miesięczny stan w późniejszym miesiącu to sprzeczność,
    którą program odmawia zamiast ją rozstrzygać. W tym samym miesiącu remanent końcowy zastępuje
    zapisany stan miesięczny (np. spis likwidacyjny na 30.06 zamiast stanu z czerwca)."""
    stany: dict[str, Decimal] = {
        miesiac: Decimal(wartosc)
        for miesiac, wartosc in conn.execute(
            "SELECT miesiac, wartosc FROM remanent_miesieczny WHERE miesiac LIKE ? ORDER BY miesiac",
            (f"{rok:04d}-%",),
        ).fetchall()
    }
    koncowy = _remanent_koncowy(conn, rok)
    if koncowy is not None:
        miesiac_koncowego = koncowy[0][:7]
        for miesiac in stany:
            if miesiac > miesiac_koncowego:
                raise KpirError(
                    f"Remanent na koniec {miesiac} jest zapisany po remanencie końcowym roku {rok} "
                    f"(na {koncowy[0]}). Remanent końcowy kończy łańcuch stanów roku, więc ten wpis "
                    f"trzeba wycofać: `kpir remanent-miesieczny-wycofaj --miesiac {miesiac} --potwierdzam`.",
                    kod="kpir.remanent_po_koncowym",
                )
        stany[miesiac_koncowego] = koncowy[1]
    return dict(sorted(stany.items()))


def roznica_narastajaco(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    """Różnica remanentowa (art. 24 ust. 2 ustawy o PIT) wchodząca do dochodu narastającego od początku
    roku do `miesiac` włącznie, RRRR-MM.

    Stan na koniec `miesiac` minus remanent początkowy roku, ale tylko wtedy, gdy na koniec `miesiac`
    jest spis miesięczny, albo `miesiac` nie jest wcześniejszy niż miesiąc remanentu końcowego roku: ten
    remanent niesie swoją różnicę do końca roku. Bez spisu na koniec miesiąca wynosi zero: art. 44 ust. 2
    ustawy o PIT wiąże korektę z tym, że podatnik na koniec miesiąca sporządza remanent. Dodatnia, gdy
    zapas wzrósł; ujemna, gdy spadł. Brak zapisanych stanów w roku daje zero."""
    kpir_model.wymagaj_format_miesiaca(miesiac)
    rok = int(miesiac[:4])
    stany = _zapisane_stany(conn, rok)
    if not stany:
        return Decimal("0")
    poczatkowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy")
    if poczatkowy is None:
        raise KpirError(
            f"Jest zapisany remanent na koniec miesiąca w roku {rok}, a brak remanentu początkowego "
            f"tego roku. Bez niego nie ma różnicy remanentowej: zapisz remanent początkowy "
            f"(`kpir remanent --rok {rok}`).",
            kod="kpir.remanent_wymagany",
        )
    koncowy = _remanent_koncowy(conn, rok)
    if koncowy is not None and miesiac >= koncowy[0][:7]:
        return koncowy[1] - poczatkowy
    if miesiac not in stany:
        return Decimal("0")
    return stany[miesiac] - poczatkowy


def korekta_remanentowa_miesiaca(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    """Różnica remanentowa wchodząca do dochodu samego `miesiac`, RRRR-MM: przyrost wartości narastającej
    względem poprzedniego miesiąca roku. Suma przyrostów od stycznia równa się `roznica_narastajaco`, więc
    narastające sumy (zaliczka, składka) liczą każdą korektę raz. Od stycznia poprzednia wartość to zero."""
    kpir_model.wymagaj_format_miesiaca(miesiac)
    rok, numer = int(miesiac[:4]), int(miesiac[5:7])
    biezaca = roznica_narastajaco(conn, miesiac)
    if numer == 1:
        return biezaca
    return biezaca - roznica_narastajaco(conn, f"{rok:04d}-{numer - 1:02d}")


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


def spisy_roku(conn: sqlite3.Connection, rok: int) -> tuple[tuple[date, Decimal], ...]:
    """Zapisane spisy miesięczne roku jako `(data spisu, wartość)`, po miesiącu. Wchodzą do JPK_PKPiR
    (`PKPIRSpis`); sam spis roczny stoi w P_2 i nie jest tu liczony. Miesiąc remanentu końcowego i późniejsze
    pomija się: stan miesięczny tam został zastąpiony spisem końcowym, a plik nie może go mieć dwa razy."""
    koncowy = _remanent_koncowy(conn, rok)
    return tuple(
        (date.fromisoformat(data), Decimal(wartosc))
        for miesiac, data, wartosc in conn.execute(
            "SELECT miesiac, data, wartosc FROM remanent_miesieczny WHERE miesiac LIKE ? ORDER BY miesiac",
            (f"{rok:04d}-%",),
        ).fetchall()
        if koncowy is None or miesiac < koncowy[0][:7]
    )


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
    remanent roczny), brak remanentu początkowego roku, ujemną wartość albo kwotę z więcej niż dwoma
    miejscami po przecinku, zapis drugi raz na ten sam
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
    if wartosc != wartosc.quantize(Decimal("0.01")):
        raise KpirError(
            f"Kwota remanentu {wartosc} ma więcej niż dwa miejsca po przecinku. Kwota idzie do pliku do urzędu "
            "w groszach, więc program odmawia.",
            kod="kpir.remanent_wiecej_niz_grosze",
        )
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
