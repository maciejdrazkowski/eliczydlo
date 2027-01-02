"""Usługa ewidencji przebiegu pojazdu w KPiR: okna, stany licznika, przejazdy, potwierdzenia i odczyty.

Kartotekę pojazdów prowadzi `vat.usluga_pojazd`, więc numer pojazdu sprawdza ona. Zapisy idą w transakcji
i mają wpis w dzienniku. Odczyty niczego nie zapisują. Stan licznika, przejazd i potwierdzenie są decyzjami:
cofnięcie to osobny wiersz z `cofa_id`, więc czynny wiersz nie ma cofnięcia.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from eliczydlo.moduly.kpir.dane_pojazd import (
    CofnijPrzejazd,
    DaneKilometrowki,
    DanePrzebiegu,
    DodajPrzejazd,
    PojazdSpecjalny,
    PotwierdzOkres,
    Przejazd,
    RozpocznijEwidencje,
    WynikPrzebiegu,
    ZakonczEwidencje,
    ZapiszLicznik,
)
from eliczydlo.moduly.kpir.reguly_pojazd import (
    WYBOR_EWIDENCJA_KILOMETROWKI,
    WYBOR_EWIDENCJA_PRZEBIEGU,
    WYBOR_POJAZD_SPECJALNY,
)
from eliczydlo.moduly.kpir.usluga_obowiazek import dostepnosc_ksiegi
from eliczydlo.moduly.vat import usluga_pojazd as vat_pojazd
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan

# Kody odmów zgłaszane w tym pliku. Przejazd poza oknem ma kod z tabeli kroku, a cofnięcie nieczynnego wpisu
# ma kod spoza tabeli, który wymaga zatwierdzenia przez prowadzącego.
KODY_ODMOW: tuple[str, ...] = (
    "kpir.przejazd_poza_ewidencja",
    "kpir.przejazd_nie_czynny",
)

_KONIEC_SWIATA = "9999-12-31"


def _czynny(alias: str, tabela: str) -> str:
    # Cofnięcie to osobny wiersz z `cofa_id`, więc czynny wiersz nie ma cofnięcia i nie jest cofnięty.
    return f"{alias}.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM {tabela} AS c WHERE c.cofa_id = {alias}.id)"


def _poza_ewidencja(pole: str) -> Odmowa:
    return Odmowa(
        "kpir.przejazd_poza_ewidencja",
        "W tym dniu ewidencja pojazdu nie była prowadzona.",
        "Popraw dzień albo rozpocznij ewidencję.",
        pole=pole,
    )


def _miesiace(okres: Okres) -> tuple[date, ...]:
    """Pierwsze dni miesięcy, które okres obejmuje. Potwierdzenie zapisuje się za każdy miesiąc osobno."""
    wynik: list[date] = []
    biezacy = date(okres.od.year, okres.od.month, 1)
    while biezacy <= okres.do:
        wynik.append(biezacy)
        rok = biezacy.year + (biezacy.month // 12)
        biezacy = date(rok, biezacy.month % 12 + 1, 1)
    return tuple(wynik)


def _ewidencja_na_dzien(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> tuple[int, Okno] | None:
    wiersz: tuple[int, str, str | None] | None = conn.execute(
        'SELECT id, od, "do" FROM pojazd_ewidencja WHERE pojazd_id = ? AND od <= ? '
        f"AND COALESCE(\"do\", '{_KONIEC_SWIATA}') >= ?",
        (pojazd_id, dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    if wiersz is None:
        return None
    koniec = None if wiersz[2] is None else date.fromisoformat(wiersz[2])
    return wiersz[0], Okno(date.fromisoformat(wiersz[1]), koniec)


def _ewidencja_otwarta(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> int | None:
    # Zamknąć można tylko okno bez końca, które już się zaczęło.
    wiersz: tuple[int] | None = conn.execute(
        'SELECT id FROM pojazd_ewidencja WHERE pojazd_id = ? AND "do" IS NULL AND od <= ?',
        (pojazd_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def _zamknij_ewidencje(conn: sqlite3.Connection, ewidencja_id: int, dzien: date) -> None:
    conn.execute(
        'UPDATE pojazd_ewidencja SET "do" = ? WHERE id = ? AND "do" IS NULL',
        (dzien.isoformat(), ewidencja_id),
    )


def _stan_na_dzien(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> int | None:
    """Ostatni czynny stan licznika z dnia nie późniejszego niż `dzien`, z dowolnego okna pojazdu."""
    wiersz: tuple[int] | None = conn.execute(
        "SELECT a.stan_km FROM pojazd_licznik AS a JOIN pojazd_ewidencja AS e ON e.id = a.ewidencja_id "
        f"WHERE e.pojazd_id = ? AND a.dzien <= ? AND {_czynny('a', 'pojazd_licznik')} "
        "ORDER BY a.dzien DESC, a.id DESC LIMIT 1",
        (pojazd_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def _przejazdy(conn: sqlite3.Connection, pojazd_id: int, okres: Okres) -> tuple[Przejazd, ...]:
    """Czynne przejazdy z dni okresu, w kolejności okna i numeru. Numer liczy się w obrębie okna."""
    wiersze = conn.execute(
        "SELECT a.nr, a.dzien, a.cel, a.skad, a.dokad, a.km, a.osoba, a.podatnik, a.udostepnienie, "
        "a.licznik_wydania, a.licznik_zwrotu, e.od "
        "FROM pojazd_przejazd AS a JOIN pojazd_ewidencja AS e ON e.id = a.ewidencja_id "
        f"WHERE e.pojazd_id = ? AND a.dzien BETWEEN ? AND ? AND {_czynny('a', 'pojazd_przejazd')} "
        "ORDER BY e.od, a.nr, a.id",
        (pojazd_id, okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    return tuple(
        Przejazd(
            nr=int(w[0]),
            dzien=date.fromisoformat(w[1]),
            cel=w[2] or "",
            skad=w[3] or "",
            dokad=w[4] or "",
            km=int(w[5]),
            osoba=w[6] or "",
            podatnik=bool(w[7]),
            udostepnienie=bool(w[8]),
            licznik_wydania=None if w[9] is None else int(w[9]),
            licznik_zwrotu=None if w[10] is None else int(w[10]),
            okno_od=date.fromisoformat(w[11]),
        )
        for w in wiersze
    )


def _potwierdzenie(conn: sqlite3.Connection, pojazd_id: int, okres: Okres) -> date | None:
    """Dzień ostatniego czynnego potwierdzenia za miesiące okresu. Brak potwierdzenia to None."""
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT MAX(a.dzien) FROM pojazd_potwierdzenie AS a JOIN pojazd_ewidencja AS e ON e.id = a.ewidencja_id "
        f"WHERE e.pojazd_id = ? AND a.okres BETWEEN ? AND ? AND {_czynny('a', 'pojazd_potwierdzenie')}",
        (pojazd_id, f"{okres.od:%Y-%m}", f"{okres.do:%Y-%m}"),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return date.fromisoformat(wiersz[0])


def _najwyzszy_nr(conn: sqlite3.Connection, ewidencja_id: int) -> int:
    # Cofnięty przejazd zostaje z numerem, więc jego numer się nie zwalnia.
    (nr,) = conn.execute(
        "SELECT COALESCE(MAX(nr), 0) FROM pojazd_przejazd WHERE ewidencja_id = ?", (ewidencja_id,)
    ).fetchone()
    return int(nr)


def _przejazd_czynny(conn: sqlite3.Connection, przejazd_id: int) -> bool:
    wiersz = conn.execute(
        f"SELECT 1 FROM pojazd_przejazd AS a WHERE a.id = ? AND {_czynny('a', 'pojazd_przejazd')}",
        (przejazd_id,),
    ).fetchone()
    return wiersz is not None


def _prawda(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def okno_ewidencji(k: Kontekst, pojazd_id: int, dzien: date) -> Okno | None:
    """Okno ewidencji pojazdu obejmujące dzień albo None, gdy tego dnia ewidencji nie było."""
    znalezione = _ewidencja_na_dzien(k.conn, pojazd_id, dzien)
    return None if znalezione is None else znalezione[1]


def najstarszy_pelny_miesiac(k: Kontekst, pojazd_id: int, dzien: date) -> Okres | None:
    """Najstarszy miesiąc, który ewidencja obejmująca dzień pokrywa w całości, albo None.

    Ewidencja od 30.04 nie obejmuje kwietnia w całości, więc pierwszym pełnym miesiącem jest maj.
    """
    okno = okno_ewidencji(k, pojazd_id, dzien)
    if okno is None:
        return None
    start = okno.od if okno.od.day == 1 else date(okno.od.year + (okno.od.month == 12), okno.od.month % 12 + 1, 1)
    miesiac = Okres.miesiac(start.year, start.month)
    if okno.do is not None and miesiac.do > okno.do:
        return None
    return miesiac


def dostepnosc_przebiegu(k: Kontekst, dzien: date) -> Dostepnosc:
    """Ewidencja przebiegu dla firmy zwolnionej z VAT nie jest potrzebna, więc operacja jest niedotyczy."""
    ksiega = dostepnosc_ksiegi(k, dzien)
    if ksiega.stan is not Stan.LICZY:
        return ksiega
    return WYBOR_EWIDENCJA_PRZEBIEGU.dostepnosc(k.firma.na_dzien(dzien), dzien)


def rozpocznij_ewidencje(k: Kontekst, p: RozpocznijEwidencje) -> int:
    # Istnienie pojazdu sprawdza VAT, bo tam leży kartoteka. Brak wiersza daje `vat.pojazd_nie_istnieje`.
    vat_pojazd.pojazd(k, p.pojazd_id)
    with transakcja(k.conn):
        ewidencja_id = dodaj_zapis(
            k.conn, "pojazd_ewidencja", {"pojazd_id": p.pojazd_id, "od": p.od.isoformat(), "do": None},
            teraz=k.zegar.teraz(),
        )
        dodaj_zapis(
            k.conn, "pojazd_licznik",
            {"ewidencja_id": ewidencja_id, "dzien": p.od.isoformat(), "stan_km": p.stan_km, "rodzaj": "poczatek"},
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "kpir.pojazd_rozpocznij", "pojazd_ewidencja", ewidencja_id, None, p)
    return ewidencja_id


def zakoncz_ewidencje(k: Kontekst, p: ZakonczEwidencje) -> int:
    with transakcja(k.conn):
        ewidencja_id = _ewidencja_otwarta(k.conn, p.pojazd_id, p.dzien)
        if ewidencja_id is None:
            raise _poza_ewidencja("dzien")
        licznik_id = dodaj_zapis(
            k.conn, "pojazd_licznik",
            {"ewidencja_id": ewidencja_id, "dzien": p.dzien.isoformat(), "stan_km": p.stan_km, "rodzaj": "koniec"},
            teraz=k.zegar.teraz(),
        )
        _zamknij_ewidencje(k.conn, ewidencja_id, p.dzien)
        dziennik.zapisz(k, "kpir.pojazd_zakoncz", "pojazd_licznik", licznik_id, None, p)
    return licznik_id


def zapisz_licznik(k: Kontekst, p: ZapiszLicznik) -> int:
    with transakcja(k.conn):
        okno = _ewidencja_na_dzien(k.conn, p.pojazd_id, p.dzien)
        if okno is None:
            raise _poza_ewidencja("dzien")
        licznik_id = dodaj_zapis(
            k.conn, "pojazd_licznik",
            {"ewidencja_id": okno[0], "dzien": p.dzien.isoformat(), "stan_km": p.stan_km, "rodzaj": "koniec_okresu"},
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "kpir.pojazd_licznik", "pojazd_licznik", licznik_id, None, p)
    return licznik_id


def dodaj_przejazd(k: Kontekst, p: DodajPrzejazd) -> int:
    with transakcja(k.conn):
        okno = _ewidencja_na_dzien(k.conn, p.pojazd_id, p.dzien)
        if okno is None:
            raise _poza_ewidencja("dzien")
        ewidencja_id = okno[0]
        przejazd_id = dodaj_zapis(
            k.conn, "pojazd_przejazd",
            {
                "ewidencja_id": ewidencja_id,
                "nr": _najwyzszy_nr(k.conn, ewidencja_id) + 1,
                "dzien": p.dzien.isoformat(),
                "cel": p.cel,
                "skad": p.skad,
                "dokad": p.dokad,
                "km": p.km,
                "osoba": p.osoba,
                "podatnik": int(p.podatnik),
                "udostepnienie": int(p.udostepnienie),
                "licznik_wydania": p.licznik_wydania,
                "licznik_zwrotu": p.licznik_zwrotu,
            },
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "kpir.pojazd_przejazd", "pojazd_przejazd", przejazd_id, None, p)
    return przejazd_id


def cofnij_przejazd(k: Kontekst, p: CofnijPrzejazd) -> int:
    with transakcja(k.conn):
        if not _przejazd_czynny(k.conn, p.przejazd_id):
            raise Odmowa(
                "kpir.przejazd_nie_czynny",
                "Tego przejazdu nie ma albo już go cofnięto.",
                "Wybierz przejazd z ewidencji.",
                pole="przejazd_id",
            )
        cofniecie_id = cofnij(k.conn, "pojazd_przejazd", p.przejazd_id, powod=p.powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "kpir.pojazd_przejazd_cofnij", "pojazd_przejazd", cofniecie_id, None, p)
    return cofniecie_id


def potwierdz_okres(k: Kontekst, p: PotwierdzOkres) -> int:
    """Potwierdza ewidencję za każdy miesiąc okresu. Zwraca numer ostatniego zapisanego potwierdzenia."""
    ostatni = 0
    with transakcja(k.conn):
        for poczatek in _miesiace(p.okres):
            koniec = date(poczatek.year, poczatek.month, calendar.monthrange(poczatek.year, poczatek.month)[1])
            okno = _ewidencja_na_dzien(k.conn, p.pojazd_id, koniec)
            if okno is None:
                raise _poza_ewidencja("okres")
            ostatni = dodaj_zapis(
                k.conn, "pojazd_potwierdzenie",
                {"ewidencja_id": okno[0], "okres": f"{poczatek:%Y-%m}", "dzien": p.dzien.isoformat()},
                teraz=k.zegar.teraz(),
            )
            dziennik.zapisz(k, "kpir.pojazd_potwierdz", "pojazd_potwierdzenie", ostatni, None, p)
    return ostatni


def pokaz_przebieg(k: Kontekst, pojazd_id: int, okres: Okres) -> WynikPrzebiegu:
    pojazd = vat_pojazd.pojazd(k, pojazd_id)
    dane = DanePrzebiegu(
        nr_rejestracyjny=pojazd.nr_rejestracyjny,
        okres=okres,
        licznik_poczatek=_stan_na_dzien(k.conn, pojazd_id, okres.od),
        licznik_koniec=_stan_na_dzien(k.conn, pojazd_id, okres.do),
        przejazdy=_przejazdy(k.conn, pojazd_id, okres),
        potwierdzono=_potwierdzenie(k.conn, pojazd_id, okres),
    )
    obliczenie = policz(
        WYBOR_EWIDENCJA_PRZEBIEGU, dane, cechy=k.firma.na_dzien(okres.do), na_dzien=okres.do, przepisy=k.przepisy,
    )
    return WynikPrzebiegu(wiersze=dane.przejazdy, obliczenie=obliczenie)


def bez_ewidencji_709(k: Kontekst, pojazd: PojazdSpecjalny, dzien: date) -> bool:
    """Czy pojazd specjalny z § 2 rozporządzenia nie wymaga ewidencji przebiegu w tym dniu."""
    obliczenie = policz(
        WYBOR_POJAZD_SPECJALNY, pojazd, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy,
    )
    return _prawda(obliczenie, "bez_ewidencji")


def koszt_kilometrowki_dozwolony(k: Kontekst, d: DaneKilometrowki) -> bool:
    """Czy wydatki na przejazdy za miesiąc są kosztem przy tej ewidencji i tym potwierdzeniu."""
    koniec = d.miesiac.do
    obliczenie = policz(
        WYBOR_EWIDENCJA_KILOMETROWKI, d, cechy=k.firma.na_dzien(koniec), na_dzien=koniec, przepisy=k.przepisy,
    )
    return _prawda(obliczenie, "koszt_dozwolony")
