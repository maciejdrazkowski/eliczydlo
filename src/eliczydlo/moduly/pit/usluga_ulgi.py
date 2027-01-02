"""Usługa reszt ulg: wpis kwot z rocznika, odliczenia z kwot, cofnięcia, podatnik roku i odczyt reszt."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_ulgi import (
    ListaReszt,
    OknoUdzialu,
    PodatnikRoku,
    ResztaUlgi,
    SposobUlgi,
    Ulga,
    WierszReszty,
)
from eliczydlo.moduly.pit.podstawy import ULGA_NIE_DLA_SPOLKI, ULGA_WYMAGA_WSPOLNIKA
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.usluga import dzien_zaprzestania
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.wybor import Dostepnosc, Stan

# Odmowy zapisu i cofania, każda jako trójka kod, komunikat, co dalej.
_KWOTA_NIEDODATNIA = (
    "pit.ulga_kwota_niedodatnia",
    "Kwota ulgi musi być większa od zera.",
    "Wpisz kwotę z zeznania.",
)
_ROK_LICZENIA = (
    "pit.ulga_rok_liczenia",
    "Lata odliczenia nie mogą zaczynać się przed rokiem powstania ulgi.",
    "Wpisz rok, w którym powstała ulga, albo późniejszy.",
)
_DODATKOWA_ZA_DUZA = (
    "pit.ulga_dodatkowa_za_duza",
    "Kwota dodatkowa jest ujemna albo większa niż cała reszta.",
    "Przepisz obie kwoty z załącznika PIT/BR.",
)
_ZA_DUZA = (
    "pit.ulga_za_duza",
    "Odliczenie jest większe niż pozostała kwota ulgi.",
    "Sprawdź wcześniejsze odliczenia na liście ulg.",
)
_ULGA_UZYTA = (
    "pit.ulga_uzyta",
    "Tej kwoty użyto już w rozliczeniu.",
    "Najpierw cofnij odliczenia z późniejszych lat i pomniejszenia zaliczek.",
)
_BRAK_WPISU = (
    "pit.ulga_brak_wpisu",
    "Tego wpisu nie ma albo już go cofnięto.",
    "Wybierz wpis z listy.",
)
_BRAK_DZIALALNOSCI = (
    "pit.ulga_brak_dzialalnosci",
    "W tym roku firma nie prowadziła działalności.",
    "Wpisz ulgę za rok, w którym działalność trwała.",
)
# Odmowy dostępności ulg w zeznaniu BR, w tym samym układzie co reguła `pit.br_koszty`.
_BR_RYCZALT = (
    "pit.br_koszty_ryczalt",
    "Ta ulga nie działa przy ryczałcie.",
    "Ulgę odlicza podatnik na skali albo na podatku liniowym.",
)
_BR_SPOLKA = (
    "pit.br_koszty_spolka",
    "Ta ulga jest dla osób fizycznych.",
    "Spółka z o.o. korzysta z przepisów ustawy o CIT.",
)

KODY_ODMOW: tuple[str, ...] = (
    "pit.ulga_kwota_niedodatnia",
    "pit.ulga_rok_liczenia",
    "pit.ulga_dodatkowa_za_duza",
    "pit.ulga_za_duza",
    "pit.ulga_uzyta",
    "pit.ulga_brak_wpisu",
    "pit.ulga_brak_dzialalnosci",
    "pit.ulga_wymaga_wspolnika",
    "pit.ulga_nie_dla_spolki",
    "pit.br_koszty_ryczalt",
    "pit.br_koszty_spolka",
)


def _dzien_cech(k: Kontekst, dzien: date) -> date:
    # Cechy bierze się z dnia wcześniejszego: po zaprzestaniu firma nie ma już cech na późniejszy dzień.
    zaprzestanie = dzien_zaprzestania(k)
    return dzien if zaprzestanie is None or zaprzestanie >= dzien else zaprzestanie


def dostepnosc_ulg(k: Kontekst, dzien: date) -> Dostepnosc:
    cechy = k.firma.na_dzien(_dzien_cech(k, dzien))
    match cechy.opodatkowanie:
        case Opodatkowanie.SKALA | Opodatkowanie.LINIOWY | Opodatkowanie.RYCZALT | Opodatkowanie.U_WSPOLNIKOW:
            return Dostepnosc(Stan.LICZY, None)
        case Opodatkowanie.CIT | Opodatkowanie.CIT_ESTONSKI:
            return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*ULGA_NIE_DLA_SPOLKI).opis())
        case _:
            assert_never(cechy.opodatkowanie)


def dostepnosc_br(k: Kontekst, dzien: date) -> Dostepnosc:
    # Spółka cywilna zapisuje koszty i prawa w firmie, więc jej B+R liczy się tak jak u jednoosobowej firmy.
    cechy = k.firma.na_dzien(_dzien_cech(k, dzien))
    match cechy.opodatkowanie:
        case Opodatkowanie.SKALA | Opodatkowanie.LINIOWY | Opodatkowanie.U_WSPOLNIKOW:
            return Dostepnosc(Stan.LICZY, None)
        case Opodatkowanie.RYCZALT:
            return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*_BR_RYCZALT).opis())
        case Opodatkowanie.CIT | Opodatkowanie.CIT_ESTONSKI:
            return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*_BR_SPOLKA).opis())
        case _:
            assert_never(cechy.opodatkowanie)


def _koniec_roku(k: Kontekst, rok: int) -> date | None:
    # Koniec działalności w roku to 31 grudnia albo dzień zaprzestania. Po zaprzestaniu w roku poprzednim nie ma podatnika.
    koniec = date(rok, 12, 31)
    zaprzestanie = dzien_zaprzestania(k)
    if zaprzestanie is not None and zaprzestanie < koniec:
        koniec = zaprzestanie
    return None if koniec < date(rok, 1, 1) else koniec


def podatnik_roku(k: Kontekst, rok: int, wspolnik_id: str | None) -> PodatnikRoku | None:
    """Kto w roku odlicza ulgę i według jakich okien udziału. None: firma nie prowadziła działalności."""
    koniec = _koniec_roku(k, rok)
    if koniec is None:
        return None
    cechy = k.firma.na_dzien(koniec)
    match cechy.forma:
        case Forma.JDG:
            return PodatnikRoku(None, cechy, (OknoUdzialu(Okno(date(rok, 1, 1), koniec), 1, 1),))
        case Forma.SPOLKA_CYWILNA:
            return _podatnik_spolki_cywilnej(k, rok, koniec, wspolnik_id)
        case Forma.SPOLKA_ZOO:
            raise Odmowa(*ULGA_NIE_DLA_SPOLKI)
        case _:
            assert_never(cechy.forma)


def _podatnik_spolki_cywilnej(k: Kontekst, rok: int, koniec: date, wspolnik_id: str | None) -> PodatnikRoku | None:
    if wspolnik_id is None:
        raise Odmowa(*ULGA_WYMAGA_WSPOLNIKA, pole="wspolnik_id")
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        return None
    poczatek = date(rok, 1, 1)
    okna: list[OknoUdzialu] = []
    ostatni: tuple[str, date] | None = None
    for wiersz in usluga_osoby.okna_osoby(k, osoba_id, rok):
        # Okno wspólnika przycina się do roku i do końca działalności, bo poza nią udziału nie ma.
        od = max(wiersz.od, poczatek)
        do = koniec if wiersz.do is None else min(wiersz.do, koniec)
        if od > do:
            continue
        okna.append(OknoUdzialu(Okno(od, do), wiersz.licznik, wiersz.mianownik))
        ostatni = (wiersz.id, do)
    if ostatni is None:
        return None
    wspolnik, ostatni_dzien = ostatni
    return PodatnikRoku(osoba_id, k.firma.cechy_wspolnika(wspolnik, ostatni_dzien), tuple(okna))


def osoba_do_zapisu(k: Kontekst, rok: int, wspolnik_id: str | None) -> int | None:
    """Osoba, na którą wpisuje się ulgę za rok powstania. None to właściciel JDG, a brak działalności odmawia."""
    podatnik = podatnik_roku(k, rok, wspolnik_id)
    if podatnik is None:
        raise Odmowa(*_BRAK_DZIALALNOSCI, pole="rok_powstania")
    return podatnik.osoba_id


def reszty_ulgi(k: Kontekst, ulga: Ulga, rok: int, osoba_id: int | None) -> tuple[ResztaUlgi, ...]:
    """Czynne kwoty ulgi z lat przed rokiem, od najstarszej. Wiersze z resztą 0 też wchodzą."""
    return tuple(
        ResztaUlgi(
            ulga_kwota_id=wiersz.id,
            rok_powstania=wiersz.rok_powstania,
            rok_liczenia=wiersz.rok_liczenia,
            kwota=z_groszy(wiersz.kwota_gr),
            wykorzystano=z_groszy(wiersz.wykorzystano_gr),
            reszta=z_groszy(wiersz.kwota_gr - wiersz.wykorzystano_gr),
            dodatkowa=z_groszy(min(wiersz.dodatkowa_gr, wiersz.kwota_gr - wiersz.wykorzystano_gr)),
        )
        for wiersz in baza.czynne_reszty_ulgi(k.conn, ulga.value, rok, osoba_id)
    )


def _lata(k: Kontekst, ulga: Ulga, dzien: date) -> int | None:
    # Każda ulga z resztą ma liczbę lat z przepisu, którego czyta jej reguła. BR liczy N02-3, a ASI nie ma reszty.
    match ulga:
        case Ulga.PROTOTYP:
            klucz = "pit.ulga_prototyp_lata"
        case Ulga.ZWIEKSZENIE_PRZYCHODOW:
            klucz = "pit.ekspansja_lata"
        case Ulga.TERMOMODERNIZACJA:
            klucz = "pit.termo_lata_odliczania"
        case Ulga.ZABYTKI:
            klucz = "pit.zabytki_lata"
        case Ulga.TERMINAL:
            klucz = "pit.terminal_lata"
        case Ulga.WOT:
            klucz = "pit.wot_lata"
        case Ulga.ROBOTYZACJA:
            klucz = "pit.robotyzacja_lata"
        case Ulga.BR | Ulga.ASI:
            return None
        case _:
            assert_never(ulga)
    return int(k.przepisy.wartosc(klucz, dzien).wartosc)


def lista_reszt(k: Kontekst, rok: int, wspolnik_id: str | None) -> ListaReszt:
    """Reszty wszystkich ulg za rok. Brak podatnika w roku oddaje pustą listę."""
    podatnik = podatnik_roku(k, rok, wspolnik_id)
    if podatnik is None:
        return ListaReszt(wiersze=(), uwagi=())
    dzien = date(rok, 12, 31)
    wiersze: list[WierszReszty] = []
    for ulga in Ulga:
        lata = _lata(k, ulga, dzien)
        for reszta in reszty_ulgi(k, ulga, rok, podatnik.osoba_id):
            wiersze.append(
                WierszReszty(
                    id=reszta.ulga_kwota_id,
                    ulga=ulga,
                    rok_powstania=reszta.rok_powstania,
                    ostatni_rok=None if lata is None else reszta.rok_liczenia + lata,
                    kwota=reszta.kwota,
                    wykorzystano=reszta.wykorzystano,
                    reszta=reszta.reszta,
                )
            )
    return ListaReszt(wiersze=tuple(wiersze), uwagi=())


def zapisz_kwote_ulgi(
    k: Kontekst,
    ulga: Ulga,
    rok_powstania: int,
    rok_liczenia: int,
    osoba_id: int | None,
    kwota: Decimal,
    dodatkowa: Decimal = Decimal(0),
) -> int:
    if kwota <= 0:
        raise Odmowa(*_KWOTA_NIEDODATNIA, pole="kwota")
    # Termomodernizacja liczy lata od pierwszego wydatku, więc jej rok liczenia może być wcześniejszy.
    if ulga is not Ulga.TERMOMODERNIZACJA and rok_liczenia < rok_powstania:
        raise Odmowa(*_ROK_LICZENIA, pole="rok_liczenia")
    if dodatkowa < 0 or dodatkowa > kwota:
        raise Odmowa(*_DODATKOWA_ZA_DUZA, pole="dodatkowa")
    kwota_gr = na_grosze(kwota)
    dodatkowa_gr = na_grosze(dodatkowa)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.zapisz_kwote_ulgi")
        try:
            kwota_id = baza.dodaj_kwote_ulgi(
                k.conn,
                ulga=ulga.value,
                rok_powstania=rok_powstania,
                rok_liczenia=rok_liczenia,
                osoba_id=osoba_id,
                kwota_gr=kwota_gr,
                dodatkowa_gr=dodatkowa_gr,
                teraz=teraz,
            )
        except sqlite3.IntegrityError as blad:
            # Wyzwalacz czynnej kwoty zwraca odmowę, a inny błąd bazy zostaje błędem programu.
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(
            k, "pit.ulga_kwota_zapisz", "ulga_kwota", kwota_id, None, baza.wczytaj_kwote_ulgi(k.conn, kwota_id)
        )
    return kwota_id


def zapisz_odliczenie_ulgi(
    k: Kontekst,
    ulga_kwota_id: int,
    rok: int,
    kwota: Decimal,
    sposob: SposobUlgi = SposobUlgi.ODLICZENIE,
    miesiac: Okres | None = None,
    obliczenie_id: int | None = None,
) -> int:
    """Odlicza część kwoty ulgi. Miesiąc bierze się z początku okresu i zapisuje jako RRRR-MM."""
    if kwota <= 0:
        raise Odmowa(*_KWOTA_NIEDODATNIA, pole="kwota")
    kwota_gr = na_grosze(kwota)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.zapisz_odliczenie_ulgi")
        wiersz = baza.wczytaj_kwote_ulgi(k.conn, ulga_kwota_id)
        if wiersz is None or not baza.kwota_ulgi_czynna(k.conn, ulga_kwota_id):
            raise Odmowa(*_BRAK_WPISU, pole="ulga_kwota_id")
        if baza.suma_odliczen_ulgi_gr(k.conn, ulga_kwota_id) + kwota_gr > wiersz.kwota_gr:
            raise Odmowa(*_ZA_DUZA, pole="kwota")
        miesiac_tekst = None if miesiac is None else f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
        try:
            odliczenie_id = baza.dodaj_odliczenie_ulgi(
                k.conn,
                ulga_kwota_id=ulga_kwota_id,
                rok=rok,
                miesiac=miesiac_tekst,
                sposob=sposob.value,
                kwota_gr=kwota_gr,
                obliczenie_id=obliczenie_id,
                teraz=teraz,
            )
        except sqlite3.IntegrityError as blad:
            # Zły układ sposobu, miesiąca i obliczenia zatrzymuje CHECK bazy, więc błąd zostaje błędem programu.
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(
            k,
            "pit.ulga_odliczenie_zapisz",
            "ulga_odliczenie",
            odliczenie_id,
            None,
            baza.wczytaj_odliczenie_ulgi(k.conn, odliczenie_id),
        )
    return odliczenie_id


def cofnij_kwote_ulgi(k: Kontekst, ulga_kwota_id: int, powod: str) -> int:
    if not baza.kwota_ulgi_czynna(k.conn, ulga_kwota_id):
        raise Odmowa(*_BRAK_WPISU)
    if baza.suma_odliczen_ulgi_gr(k.conn, ulga_kwota_id) > 0:
        raise Odmowa(*_ULGA_UZYTA)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.cofnij_kwote_ulgi")
        cofniecie_id = baza.cofnij_kwote_ulgi(k.conn, ulga_kwota_id, powod, teraz)
        dziennik.zapisz(
            k,
            "pit.ulga_kwota_cofnij",
            "ulga_kwota",
            cofniecie_id,
            None,
            baza.wczytaj_kwote_ulgi(k.conn, cofniecie_id),
            powod=powod,
        )
    return cofniecie_id


def cofnij_odliczenie_ulgi(k: Kontekst, odliczenie_id: int, powod: str) -> int:
    if not baza.odliczenie_ulgi_czynne(k.conn, odliczenie_id):
        raise Odmowa(*_BRAK_WPISU)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.cofnij_odliczenie_ulgi")
        cofniecie_id = baza.cofnij_odliczenie_ulgi(k.conn, odliczenie_id, powod, teraz)
        dziennik.zapisz(
            k,
            "pit.ulga_odliczenie_cofnij",
            "ulga_odliczenie",
            cofniecie_id,
            None,
            baza.wczytaj_odliczenie_ulgi(k.conn, cofniecie_id),
            powod=powod,
        )
    return cofniecie_id

