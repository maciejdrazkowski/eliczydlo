"""Usługa płatnika przy zasiłkach: termin wpłaty podatku i kto wypłaca zasiłek. Nic nie zapisuje."""

from __future__ import annotations

import calendar
from datetime import date
from typing import assert_never

from eliczydlo.moduly.place.dane_platnik import (
    DanePlatnikaZasilkow,
    DaneTerminuPodatku,
    DaneWyplacajacego,
    RodzajUbezpieczonego,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.reguly_platnik import WYBOR_PLATNIKA_ZASILKOW, WYBOR_TERMINU_PODATKU
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.moduly.place.usluga_umowy_odczyt import osoby_z_chorobowym
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.usluga_osoby import osoby
from eliczydlo.moduly.zus.usluga_tytul import podleganie
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def termin_podatku(k: Kontekst, miesiac: Okres) -> Obliczenie:
    # Termin liczy się od ostatniego dnia miesiąca pobrania, od tego dnia przepis liczy miesiąc wpłaty.
    return policz(
        WYBOR_TERMINU_PODATKU,
        DaneTerminuPodatku(),
        cechy=k.firma.na_dzien(miesiac.do),
        na_dzien=miesiac.do,
        przepisy=k.przepisy,
    )


def kto_wyplaca(k: Kontekst, umowa_id: int, dzien: date, d: DaneWyplacajacego) -> Obliczenie:
    # Umowa musi istnieć na dzień zasiłku, a jej rodzaj ustala, kim jest ubezpieczony.
    u = umowa(k, umowa_id, dzien)
    dane = DanePlatnikaZasilkow(
        rodzaj=_rodzaj(u.rodzaj),
        liczba_ubezpieczonych=_liczba(k, dzien, d),
        po_ustaniu=d.po_ustaniu,
        zus_wyplaca_od_poprzedniego_roku=d.zus_od_poprzedniego_roku,
    )
    return policz(WYBOR_PLATNIKA_ZASILKOW, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _rodzaj(rodzaj: RodzajUmowy) -> RodzajUbezpieczonego:
    # Każda umowa płacowa daje pracownika albo zleceniobiorcę. Pozostałe kategorie ubezpieczonych wchodzą tylko przez dane firmy.
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE | RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.POWOLANIE | RodzajUmowy.UMOWA_O_DZIELO:
            return RodzajUbezpieczonego.PRACOWNIK_ALBO_ZLECENIOBIORCA
        case _:
            assert_never(rodzaj)


def _liczba(k: Kontekst, dzien: date, d: DaneWyplacajacego) -> int:
    if d.liczba_ubezpieczonych is not None:
        # Podana liczba zastępuje policzoną, także gdy firma zaczęła się dawniej.
        return d.liczba_ubezpieczonych
    # Liczba jest stanem na 30 listopada roku przed zasiłkiem. Program nie zgaduje liczby, której nie zna.
    stan = date(dzien.year - 1, 11, 30)
    if _poczatek_firmy(k) > stan:
        raise _brak_liczby()
    liczba = osoby_z_chorobowym(k, stan) + _wlasciciel_i_wspolpracujacy(k, stan)
    if liczba == 0:
        # Gdy nikogo nie zgłoszono na ten dzień, liczy się pierwszy miesiąc zgłoszenia, którego program nie zna.
        raise _brak_liczby()
    return liczba


def _brak_liczby() -> Odmowa:
    return Odmowa(
        "place.brak_liczby_ubezpieczonych",
        "Nie wiadomo, ile osób było zgłoszonych do ubezpieczenia chorobowego 30 listopada poprzedniego roku.",
        "Wpisz tę liczbę.",
        pole="liczba_ubezpieczonych",
    )


def _poczatek_firmy(k: Kontekst) -> date:
    return min(okres.okno.od for okres in k.firma.okresy)


def _wlasciciel_i_wspolpracujacy(k: Kontekst, stan: date) -> int:
    # Właściciel i osoby współpracujące liczą się tylko w jednoosobowej działalności. Wspólnik spółki ma własnego płatnika.
    if k.firma.na_dzien(stan).forma is not Forma.JDG:
        return 0
    miesiac = Okres(date(stan.year, stan.month, 1), date(stan.year, stan.month, calendar.monthrange(stan.year, stan.month)[1]))
    liczba = 0
    for rola in (Rola.WLASCICIEL, Rola.OSOBA_WSPOLPRACUJACA):
        for osoba in osoby(k, rola):
            if not osoba.wycofana and _ma_chorobowe(k, osoba.id, miesiac, stan):
                liczba += 1
    return liczba


def _ma_chorobowe(k: Kontekst, osoba_id: int, miesiac: Okres, dzien: date) -> bool:
    return any(
        okno.chorobowe and not okno.zawieszone and okno.okres.od <= dzien <= okno.okres.do
        for okno in podleganie(k, osoba_id, miesiac)
    )
