"""Zamknięcie miesiąca: blokada edycji + jedyny, wąski wyjątek —
uzupełnienie kolumny 3 (nr KSeF) po fakcie (akapit
"Jedyny wyjątek od blokady zamkniętego okresu").
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul


class MiesiacJuzZamknietyError(RuntimeError):
    pass


class KolumnaJuzUzupelnionaError(RuntimeError):
    """kol. 3 nie jest pusta — 'uzupełnienie' dotyczy tylko pustej
    kolumny, nie nadpisania istniejącej wartości."""


def czy_zamkniety(conn: sqlite3.Connection, okres: str) -> bool:
    return kpir_model.czy_miesiac_zamkniety(conn, okres)


def zamknij_miesiac(conn: sqlite3.Connection, okres: str) -> None:
    """`okres` w formacie 'YYYY-MM'. Blokuje dalszą edycję wpisów tego
    miesiąca (poza uzupelnij_nr_ksef) i zapisuje sumę kontrolną.

    TA FUNKCJA NIE JEST BRAMKĄ i nią nie będzie. Sprawdza jedno: czy
    miesiąc nie jest już zamknięty. Warunki „czy w ogóle wolno zamknąć"
    — otwarte próby wysyłki do KSeF i do bramki JPK, duplikaty
    dokumentów — czytają tabele `proba_wysylki_ksef`, `proba_wysylki_jpk`
    i `dokument`, a pakietowi `kpir` nie wolno zależeć od `ksef`, `jpk`
    ani `dokumenty`. Bramka mieszka
    więc piętro wyżej, w `uslugi.rozliczenie.waliduj_gotowosc_miesiaca`
    (jedna bramka, nie dwie osobne), i to
    `uslugi.kpir.zamknij_miesiac_i_eksportuj` jest JEDYNĄ drogą, którą
    wolno zamykać miesiąc z CLI i z okna.

    Wołanie tej funkcji wprost omija bramkę — i tylko dlatego jest
    dozwolone w `uslugi/`, że tam bramka stoi linijkę wyżej, w tej samej
    transakcji."""
    # Sprawdzenie „czy już zamknięty" i odczyt wpisów do sumy kontrolnej
    # muszą być w tej samej transakcji co zapis zamknięcia: poza nią
    # równoległy pisarz mógłby dopisać wpis do miesiąca po policzeniu sumy,
    # a pieczęć opisywałaby księgę, której nie ma.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        if czy_zamkniety(conn, okres):
            raise MiesiacJuzZamknietyError(f"Miesiąc {okres} jest już zamknięty.")

        wpisy = conn.execute(
            """
            SELECT kol11_razem_przychod, kol12_zakup_towarow,
                   kol13_koszty_uboczne_zakupu, kol16_razem_wydatki
            FROM kpir_wpis WHERE miesiac = ?
            """,
            (okres,),
        ).fetchall()

        suma_przychodu = sum(
            (Decimal(r["kol11_razem_przychod"]) for r in wpisy), Decimal("0")
        )
        suma_kosztow = sum(
            (
                Decimal(r["kol12_zakup_towarow"])
                + Decimal(r["kol13_koszty_uboczne_zakupu"])
                + Decimal(r["kol16_razem_wydatki"])
                for r in wpisy
            ),
            Decimal("0"),
        )
        suma_kontrolna = f"przychod={suma_przychodu};koszty={suma_kosztow}"

        conn.execute(
            "UPDATE kpir_wpis SET miesiac_zamkniety = 1 WHERE miesiac = ?", (okres,)
        )
        # Czym to było policzone. Suma kontrolna mówi, co było w
        # księdze; wersja reguł — jakimi kwotami przepisowymi liczono
        # zaliczkę i składkę tego miesiąca. Poprawka stawki wprowadzona
        # do programu później zmienia wynik dla tego samego okresu i bez
        # tego zapisu nie zostawia po sobie żadnego śladu.
        pierwszy_dzien = date(int(okres[:4]), int(okres[5:7]), 1)
        # Miesiąc spoza zakresu zakodowanych reguł zamyka się normalnie —
        # zamknięcie księgi to czynność księgowa, nie podatkowa, i nie ma
        # powodu blokować jej dlatego, że ZUS nie ogłosił jeszcze kwot.
        # Stał tu kiedyś `except BrakRegulyError` z `wersja = None`, który
        # nie mógł się odpalić NIGDY: `wersja_regul` łykało brak reguły
        # w środku i zwracało skrót z niepełnego zestawu. Niepełną wiedzę niesie teraz sam stempel (przedrostek
        # `niepelne-`), więc jest co zapisać zamiast NULL-a i nie trzeba
        # wybierać między zamknięciem miesiąca a prawdą o nim.
        wersja = rejestr_regul.wersja_regul(pierwszy_dzien)
        conn.execute(
            "INSERT INTO zamkniecie_miesiaca "
            "(okres, suma_kontrolna_kpir, wersja_regul) VALUES (?, ?, ?)",
            (okres, suma_kontrolna, wersja),
        )
        dziennik.zapisz(
            conn,
            operacja="zamkniecie_miesiaca",
            encja="zamkniecie_miesiaca",
            dane_po={
                "okres": okres,
                "suma_kontrolna": suma_kontrolna,
                "liczba_wpisow": len(wpisy),
                "wersja_regul": wersja,
            },
        )


def uzupelnij_nr_ksef(conn: sqlite3.Connection, wpis_id: int, nr_ksef: str) -> None:
    """Jedyny dozwolony wyjątek od blokady zamkniętego okresu:
    uzupełnienie WYŁĄCZNIE kolumny 3 (nr KSeF) — działa niezależnie od
    tego, czy miesiąc wpisu jest zamknięty, ale TYLKO gdy kolumna 3
    jest jeszcze pusta (uzupełnienie, nie nadpisanie). Nie zmienia
    żadnej innej kolumny ani kwoty. Logowane w dziennik_zdarzen."""
    # Sprawdzenie „kolumna 3 jest jeszcze pusta" czyta stan bazy i musi
    # dzielić transakcję z UPDATE-em — inaczej dwóch pisarzy przeszłoby je
    # jednocześnie i drugi nadpisałby numer wpisany przez pierwszego, czyli
    # dokładnie to, przed czym broni `KolumnaJuzUzupelnionaError`.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT kol3_nr_ksef FROM kpir_wpis WHERE id = ?", (wpis_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Brak wpisu KPIR id={wpis_id}")
        if row["kol3_nr_ksef"]:
            raise KolumnaJuzUzupelnionaError(
                f"Wpis id={wpis_id} ma już wypełnioną kolumnę 3 "
                f"({row['kol3_nr_ksef']!r})."
            )
        if not nr_ksef:
            raise ValueError("nr_ksef nie może być puste.")

        conn.execute(
            "UPDATE kpir_wpis SET kol3_nr_ksef = ? WHERE id = ?", (nr_ksef, wpis_id)
        )
        dziennik.zapisz(
            conn,
            operacja="uzupelnienie_kol3_nr_ksef",
            encja="kpir_wpis",
            dane_przed={"id": wpis_id, "kol3_nr_ksef": None},
            dane_po={"id": wpis_id, "kol3_nr_ksef": nr_ksef},
        )
