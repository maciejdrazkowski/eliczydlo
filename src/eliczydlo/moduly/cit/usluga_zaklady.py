"""Usługa informacji o zakładach CIT-ST: zapis zakładów roku, ich odczyt, złożenie i zobowiązanie.

Zapis zakładów i gminy siedziby idzie w jednej transakcji, a odmowę wyzwalacza bazy zamienia na `Odmowa`.
Obowiązek liczy reguła, a złożenie czyta rdzeń, więc usługa tylko składa wejścia.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime

from eliczydlo.moduly.cit import baza_zaklady as baza
from eliczydlo.moduly.cit.dane import Temat
from eliczydlo.moduly.cit.dane_zaklady import (
    DaneZaklady,
    ListaZakladow,
    OdnotujZaklady,
    OdpowiedziZaklady,
    PokazZaklady,
    WynikZlozeniaZaklady,
    ZapisaneZaklady,
    ZapiszZaklady,
)
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_zaklady import WYBOR_ZAKLADY
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZlozenie,
    StatusZlozenia,
    ZrodloZlozenia,
    Zlozenie,
)
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = ("cit.zaklad_brak_danych", "cit.zaklad_zatrudnienie", "cit.zaklad_ta_sama_gmina")

TEMAT_ZAKLADY: Temat[OdpowiedziZaklady] = Temat(kod="zaklady", typ=OdpowiedziZaklady, kwoty=())

RODZAJ_ZLOZENIA = "CIT-ST"
KLUCZ_ZOBOWIAZANIA = "cit.informacja_zaklady"
_KLUCZ_TERMIN = "cit.informacja_zaklady_termin"
_NAZWA_ZOBOWIAZANIA = "Informacja o zakładach CIT-ST"
_ENCJA = "zaklady_cit"
_POWOD_NOWEGO_ZAPISU = "Nowy zapis zakładów roku."


def zapisz_zaklady(k: Kontekst, p: ZapiszZaklady) -> ZapisaneZaklady:
    """Zastępuje zakłady roku i gminę siedziby. Poprzednie wiersze zostają w dzienniku jako cofnięte."""
    _sprawdz_zapis(p)
    okres = _okres_roku(p.rok_kalendarzowy)
    with _zapis(k):
        for wiersz in baza.czynne(k.conn, p.rok_kalendarzowy):
            baza.cofnij(k.conn, wiersz.id, _POWOD_NOWEGO_ZAPISU, k.zegar.teraz())
        for zaklad in p.zaklady:
            baza.dodaj(k.conn, p.rok_kalendarzowy, zaklad, k.zegar.teraz())
        zapisz_odpowiedzi(k, TEMAT_ZAKLADY, okres, OdpowiedziZaklady(gmina_siedziby=p.gmina_siedziby))
    return ZapisaneZaklady(rok_kalendarzowy=p.rok_kalendarzowy, liczba=len(p.zaklady))


def pokaz_zaklady(k: Kontekst, p: PokazZaklady) -> ListaZakladow:
    return ListaZakladow(wiersze=tuple(wiersz.zaklad for wiersz in baza.czynne(k.conn, p.rok_kalendarzowy)))


def odnotuj_zlozenie_zaklady(k: Kontekst, p: OdnotujZaklady) -> WynikZlozeniaZaklady:
    wymagaj_dnia(k, p.dzien, "dzien")
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(p.dzien.year, p.dzien.month, p.dzien.day, tzinfo=WARSZAWA)
    zlozenie_id = usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=RODZAJ_ZLOZENIA,
            okres=str(p.rok_kalendarzowy),
            zlozono=zlozono,
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
        ),
    )
    return WynikZlozeniaZaklady(id=zlozenie_id, rok_kalendarzowy=p.rok_kalendarzowy)


def zobowiazania_zaklady(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Informacja za rok ma termin 31 marca roku następnego, więc w okresie szuka się lat o jeden wcześniejszych."""
    wynik: list[Zobowiazanie] = []
    for rok in sorted({okres.od.year - 1, okres.do.year - 1}):
        dzien = date(rok, 12, 31)
        if dzien < OD_ROKU_PODATKOWEGO or not _podatnik(k, dzien):
            continue
        termin = k.przepisy.termin(_KLUCZ_TERMIN, dzien, wersja_na=dzien)
        if not okres.od <= termin.dzien <= okres.do:
            continue
        pozycja = _pozycja(k, rok, termin)
        if pozycja is not None:
            wynik.append(pozycja)
    return tuple(wynik)


def _pozycja(k: Kontekst, rok: int, termin: Termin) -> Zobowiazanie | None:
    try:
        gmina = odpowiedzi(k, TEMAT_ZAKLADY, _okres_roku(rok)).gmina_siedziby
    except Odmowa as blad:
        # Bez gminy siedziby nie wiadomo, czy informacja jest potrzebna, więc pozycja zostaje z powodem, bez kwoty.
        return _zobowiazanie(rok, termin, k, blad.opis())
    zaklady = tuple(wiersz.zaklad for wiersz in baza.czynne(k.conn, rok))
    if not _obowiazek(k, DaneZaklady(rok_kalendarzowy=rok, gmina_siedziby=gmina, zaklady=zaklady)):
        return None
    return _zobowiazanie(rok, termin, k, None)


def _zobowiazanie(rok: int, termin: Termin, k: Kontekst, powod: OpisOdmowy | None) -> Zobowiazanie:
    return Zobowiazanie(
        klucz=KLUCZ_ZOBOWIAZANIA,
        nazwa=_NAZWA_ZOBOWIAZANIA,
        kwota=None,
        termin=termin,
        encja=_ENCJA,
        encja_id=f"{rok:04d}",
        zalatwiono=_zalatwiono(k, rok),
        powod_braku_kwoty=powod,
    )


def _obowiazek(k: Kontekst, dane: DaneZaklady) -> bool:
    dzien = date(dane.rok_kalendarzowy, 12, 31)
    obliczenie = policz(
        WYBOR_ZAKLADY,
        dane,
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    wartosc = obliczenie.ustalenie("obowiazek").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie obowiazek nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def _podatnik(k: Kontekst, dzien: date) -> bool:
    try:
        cechy = k.firma.na_dzien(dzien)
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma informacji o zakładach.
        if blad.kod != "firma.brak_cech":
            raise
        return False
    return WYBOR_ZAKLADY.dostepnosc(cechy, dzien).stan is Stan.LICZY


def _zalatwiono(k: Kontekst, rok: int) -> date | None:
    # Odrzucone złożenie nie załatwia informacji, a liczy się najwcześniejsze z pozostałych.
    zlozone: tuple[Zlozenie, ...] = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_ZLOZENIA, str(rok))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    if not zlozone:
        return None
    return min(z.zlozono for z in zlozone).astimezone(WARSZAWA).date()


def _sprawdz_zapis(p: ZapiszZaklady) -> None:
    if not p.gmina_siedziby.strip():
        raise Odmowa(
            kod="cit.zaklad_brak_danych",
            komunikat="Wpisz gminę siedziby spółki.",
            co_dalej="Uzupełnij gminę siedziby.",
            pole="gmina_siedziby",
        )
    gminy: set[str] = set()
    for numer, zaklad in enumerate(p.zaklady):
        if not (zaklad.gmina.strip() and zaklad.powiat.strip() and zaklad.wojewodztwo.strip()):
            raise Odmowa(
                kod="cit.zaklad_brak_danych",
                komunikat="Zakład ma puste pole gminy, powiatu albo województwa.",
                co_dalej="Uzupełnij dane zakładu.",
                pole=f"zaklady.{numer}.gmina",
            )
        if zaklad.zatrudnieni < 0:
            raise Odmowa(
                kod="cit.zaklad_zatrudnienie",
                komunikat="Liczba zatrudnionych nie może być ujemna.",
                co_dalej="Wpisz liczbę osób zatrudnionych albo zero.",
                pole=f"zaklady.{numer}.zatrudnieni",
            )
        if zaklad.gmina in gminy:
            raise Odmowa(
                kod="cit.zaklad_ta_sama_gmina",
                komunikat="Dwa zakłady leżą w tej samej gminie.",
                co_dalej="Połącz zakłady z tej gminy w jeden wpis.",
                pole=f"zaklady.{numer}.gmina",
            )
        gminy.add(zaklad.gmina)


def _okres_roku(rok: int) -> Okres:
    return Okres(date(rok, 1, 1), date(rok, 12, 31))


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
