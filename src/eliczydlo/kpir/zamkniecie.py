"""Zamknięcie miesiąca: blokada edycji + jedyny, wąski wyjątek —
uzupełnienie kolumny 3 (nr KSeF) po fakcie (akapit
"Jedyny wyjątek od blokady zamkniętego okresu").
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KpirError

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import rejestr_regul


def czy_zamkniety(conn: sqlite3.Connection, okres: str) -> bool:
    return kpir_model.czy_miesiac_zamkniety(conn, okres)


def _wyrownaj_nadwyzke_art22_7d(conn: sqlite3.Connection, okres: str) -> None:
    """Nadwyżka zmniejszenia kosztu z art. 22 ust. 7d, która weszła do przychodu przed resztami kosztów miesiąca, wraca do
    kosztów przy zamknięciu. Wyrównanie to wpis wewnętrzny: kol. 10 i kol. 15 idą o tę samą kwotę, więc przychód i koszt
    zmieniają się razem. Cel to nadwyżka z zapisanych korekt, ograniczona kosztami miesiąca przed wyrównaniem (nie mniej niż 0).
    Zamknięcie zapisuje tylko różnicę do celu: ponowne zamknięcie po otwarciu niczego nie podwaja, a storno kosztu
    po wyrównaniu zwraca nadwyżkę do przychodu (różnica jest wtedy dodatnia)."""
    marker = f"wyrownanie-art22-7d-{okres}"
    wiersze = conn.execute(
        "SELECT przychod_art22_7d, kol4_nr_dowodu FROM kpir_wpis WHERE miesiac = ? AND przychod_art22_7d IS NOT NULL",
        (okres,),
    ).fetchall()
    nadwyzka = sum((Decimal(w[0]) for w in wiersze if w[1] != marker), Decimal("0"))
    wyrownane = -sum((Decimal(w[0]) for w in wiersze if w[1] == marker), Decimal("0"))
    koszty_przed = kpir_model.suma_kosztow_do_dochodu(conn, okres) + wyrownane
    cel = min(nadwyzka, max(koszty_przed, Decimal("0")))
    delta = cel - wyrownane
    if delta == 0:
        return
    rok, numer_miesiaca = int(okres[:4]), int(okres[5:7])
    wpis_id = kpir_model._zapisz_wpis(
        conn,
        rok=rok,
        miesiac=okres,
        data_zdarzenia=date(rok, numer_miesiaca, calendar.monthrange(rok, numer_miesiaca)[1]),
        numer_dowodu=marker,
        opis="Wyrównanie nadwyżki korekt kosztu z art. 22 ust. 7d ustawy o PIT przy zamknięciu miesiąca",
        kol9=Decimal("0"),
        kol10=-delta,
        kol14=Decimal("0"),
        kol15=-delta,
        zrodlo_id=None,
        operacja="wyrownanie_art22_7d",
        dane_dziennika={"miesiac": okres, "kwota": str(delta)},
    )
    kpir_model.zapisz_nadwyzke_art22_7d(conn, wpis_id, -delta)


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
    kpir_model.wymagaj_format_miesiaca(okres)
    # Sprawdzenie „czy już zamknięty" i odczyt wpisów do sumy kontrolnej
    # muszą być w tej samej transakcji co zapis zamknięcia: poza nią
    # równoległy pisarz mógłby dopisać wpis do miesiąca po policzeniu sumy,
    # a pieczęć opisywałaby księgę, której nie ma.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        if czy_zamkniety(conn, okres):
            raise KpirError(f"Miesiąc {okres} jest już zamknięty.", kod="kpir.miesiac_juz_zamkniety")
        _wyrownaj_nadwyzke_art22_7d(conn, okres)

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
        # Ta sama funkcja co ekran Księga i stan_ksiegi: natura z kol. 14 jest już w kol. 12, 13 albo 16
        # i koszt do dochodu ją odejmuje, więc pieczęć nie może liczyć kosztów inaczej.
        suma_kosztow = kpir_model.suma_kosztow_do_dochodu(conn, okres)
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
        # Stał tu kiedyś `except` odmowy `podatki.brak_reguly` z `wersja = None`, który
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


def otworz_miesiac(conn: sqlite3.Connection, okres: str, powod: str) -> None:
    """Zdejmuje pieczęć zamknięcia z miesiąca `okres`, żeby spóźniona faktura albo zapłata z tego miesiąca dało się
    zaksięgować. Odmawia, gdy rok jest zamknięty: pieczęć roku obejmuje też ten miesiąc, więc jego zdjęcie
    podważałoby zamknięty rok. Powód jest obowiązkowy, bo trafia do dziennika razem z sumą kontrolną i wersją
    reguł, którymi miesiąc był zapieczętowany. Odmowa idzie przed jakimkolwiek zapisem."""
    kpir_model.wymagaj_format_miesiaca(okres)
    if not powod.strip():
        raise KpirError("Podaj powód otwarcia miesiąca. Trafi do dziennika zdarzeń.", kod="kpir.powod_pusty")
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        pieczec = conn.execute(
            "SELECT zamknieto_ts, suma_kontrolna_kpir, wersja_regul FROM zamkniecie_miesiaca WHERE okres = ?",
            (okres,),
        ).fetchone()
        if pieczec is None:
            raise KpirError(f"Miesiąc {okres} nie jest zamknięty.", kod="kpir.miesiac_nie_zamkniety")
        rok = int(okres[:4])
        if kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok):
            raise KpirError(
                f"Rok {rok} jest zamknięty. Miesiąca nie otwiera się po zamknięciu roku.",
                kod="kpir.rok_zamkniety",
            )

        conn.execute("DELETE FROM zamkniecie_miesiaca WHERE okres = ?", (okres,))
        conn.execute("UPDATE kpir_wpis SET miesiac_zamkniety = 0 WHERE miesiac = ?", (okres,))
        dziennik.zapisz(
            conn,
            operacja="otwarcie_miesiaca",
            encja="zamkniecie_miesiaca",
            dane_przed={
                "okres": okres,
                "suma_kontrolna_kpir": pieczec["suma_kontrolna_kpir"],
                "wersja_regul": pieczec["wersja_regul"],
                "zamknieto_ts": pieczec["zamknieto_ts"],
            },
            dane_po={"okres": okres, "powod": powod.strip()},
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
    # dokładnie to, przed czym broni odmowa `kpir.kolumna_juz_uzupelniona`.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT kol3_nr_ksef FROM kpir_wpis WHERE id = ?", (wpis_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Brak wpisu KPIR id={wpis_id}")
        if row["kol3_nr_ksef"]:
            raise KpirError(
                f"Wpis id={wpis_id} ma już wypełnioną kolumnę 3 "
                f"({row['kol3_nr_ksef']!r}).", kod="kpir.kolumna_juz_uzupelniona")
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
