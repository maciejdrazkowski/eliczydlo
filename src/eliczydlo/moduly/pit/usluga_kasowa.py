"""Usługa metody kasowej PIT: czy metodę stosuje się w roku i zapis wyboru z przychodem za rok poprzedni.

Odczyt nic nie zapisuje. Zapis idzie w jednej transakcji, a odmowy pada przed jakimkolwiek zapisem.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_kasowa import (
    DaneMetodyKasowej,
    OdczytMetodyKasowej,
    WynikMetodyKasowej,
    ZapiszMetodeKasowa,
)
from eliczydlo.moduly.pit.reguly_kasowa import METODA_KASOWA
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan

RODZAJ_METODY = "pit.metoda_kasowa"
KOD_METODY = "rok"
RODZAJ_PRZYCHODU = "pit.przychod_kasowej"
KOD_PRZYCHODU = "rok"
ZRODLO_PRZYCHODU = "uzytkownik"
WARTOSC_STOSUJE = "stosuje"
WARTOSC_NIE_STOSUJE = "nie_stosuje"
POWOD_ZMIANY = "zmiana odpowiedzi"


def metoda_kasowa(k: Kontekst, rok: int) -> bool | None:
    # Przed 2025 rokiem przepisu nie ma, więc łańcuch lat poprzednich kończy się tutaj.
    if date(rok, 12, 31) < METODA_KASOWA.od:
        return False
    # Firma założona po tym roku nie ma wyboru za ten rok. Łańcuch lat wstecz kończy się tutaj, zanim `na_dzien` odmówi.
    if rok < poczatek_dzialalnosci(k).year:
        return False
    dzien = _dzien_reguly(k, rok)
    if METODA_KASOWA.dostepnosc(k.firma.na_dzien(dzien), dzien).stan is Stan.NIE_DOTYCZY:
        return False
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_METODY, KOD_METODY, Okres.rok(rok))
    if wpis is not None:
        return _odpowiedz(wpis.wartosc)
    # Wybór z poprzedniego roku dotyczy także kolejnych lat, ale bez kwoty za poprzedni rok nie ma z czego liczyć.
    if metoda_kasowa(k, rok - 1) is not True:
        return None
    przychod = usluga_zapisy.kwota_wpisana(k, RODZAJ_PRZYCHODU, KOD_PRZYCHODU, Okres.rok(rok - 1))
    if przychod is None:
        return None
    return _stosuje(
        _licz(k, rok, przychod, data_oswiadczenia=None, wybor_z_lat=True, data_rezygnacji=None)
    )


def odczyt_metody(k: Kontekst, p: OdczytMetodyKasowej) -> WynikMetodyKasowej:
    stosuje = metoda_kasowa(k, p.rok)
    if stosuje is None:
        raise Odmowa(
            kod="pit.kasowa_brak_odpowiedzi",
            komunikat="Brak odpowiedzi, czy w tym roku stosuje się metodę kasową.",
            co_dalej="Złóż oświadczenie o metodzie kasowej albo wpisz przychód za poprzedni rok.",
            pole="rok",
        )
    return WynikMetodyKasowej(rok=p.rok, stosuje=stosuje, obliczenie=None)


def zapisz_metode_kasowa(k: Kontekst, p: ZapiszMetodeKasowa) -> WynikMetodyKasowej:
    wybor_z_lat = metoda_kasowa(k, p.rok - 1) is True
    if p.stosuje:
        if p.data_pisma is None:
            raise _brak_daty()
        obliczenie = _licz(
            k,
            p.rok,
            p.przychod_poprzedni,
            data_oswiadczenia=p.data_pisma,
            wybor_z_lat=wybor_z_lat,
            data_rezygnacji=None,
        )
        if not _stosuje(obliczenie):
            raise Odmowa(
                kod="pit.kasowa_warunki",
                komunikat="Warunki metody kasowej nie są spełnione.",
                co_dalej="Sprawdź przychód za poprzedni rok i datę oświadczenia.",
                pole="stosuje",
            )
        wynik = WynikMetodyKasowej(rok=p.rok, stosuje=True, obliczenie=obliczenie)
    elif wybor_z_lat:
        obliczenie = _licz(
            k, p.rok, p.przychod_poprzedni, data_oswiadczenia=None, wybor_z_lat=True, data_rezygnacji=p.data_pisma
        )
        # Rezygnacja po terminie nie wyłącza metody, a bez daty nie wiadomo, czy rezygnacja była w terminie.
        if _stosuje(obliczenie):
            if p.data_pisma is None:
                raise _brak_daty()
            raise Odmowa(
                kod="pit.kasowa_rezygnacja_po_terminie",
                komunikat="Rezygnacja wpłynęła po terminie, więc metoda kasowa obowiązuje w tym roku.",
                co_dalej="Zapisz, że stosujesz metodę kasową, i zrezygnuj w następnym roku.",
                pole="data_pisma",
            )
        wynik = WynikMetodyKasowej(rok=p.rok, stosuje=False, obliczenie=obliczenie)
    else:
        wynik = WynikMetodyKasowej(rok=p.rok, stosuje=False, obliczenie=None)
    _zapisz(k, p, wynik)
    return wynik


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    # Dostępność liczy ta sama tabela co wynik, więc ekran nie pokaże wyboru, którego program nie policzy.
    return METODA_KASOWA.dostepnosc(k.firma.na_dzien(dzien), dzien)


def _zapisz(k: Kontekst, p: ZapiszMetodeKasowa, wynik: WynikMetodyKasowej) -> None:
    with transakcja(k.conn):
        czynny = usluga_zapisy.oswiadczenie(k, RODZAJ_METODY, KOD_METODY, Okres.rok(p.rok))
        if czynny is not None:
            # Dwie czynne odpowiedzi za ten sam rok dawałyby niejednoznaczny odczyt, więc poprzednia cofa się tutaj.
            usluga_zapisy.cofnij_oswiadczenie(k, czynny.id, POWOD_ZMIANY)
        if p.przychod_poprzedni is not None:
            okres_przychodu = Okres.rok(p.rok - 1)
            for stara in usluga_zapisy.kwoty_wpisane(k, RODZAJ_PRZYCHODU, okres_przychodu):
                if stara.kod == KOD_PRZYCHODU and stara.okres == okres_przychodu:
                    usluga_zapisy.cofnij_kwote(k, stara.id, POWOD_ZMIANY)
            usluga_zapisy.wpisz_kwote(
                k, RODZAJ_PRZYCHODU, KOD_PRZYCHODU, okres_przychodu, p.przychod_poprzedni, ZRODLO_PRZYCHODU
            )
        wartosc = WARTOSC_STOSUJE if wynik.stosuje else WARTOSC_NIE_STOSUJE
        usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_METODY, KOD_METODY, Okres.rok(p.rok), wartosc, p.data_pisma)


def _licz(
    k: Kontekst,
    rok: int,
    przychod: Decimal | None,
    *,
    data_oswiadczenia: date | None,
    wybor_z_lat: bool,
    data_rezygnacji: date | None,
) -> Obliczenie:
    rozpoczecie = _rozpoczecie(k, rok)
    dzien = _dzien_reguly(k, rok)
    dane = DaneMetodyKasowej(
        przychod_poprzedni=przychod,
        rozpoczecie=rozpoczecie,
        data_oswiadczenia=data_oswiadczenia,
        wybor_z_lat=wybor_z_lat,
        data_rezygnacji=data_rezygnacji,
    )
    return policz(METODA_KASOWA, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _dzien_reguly(k: Kontekst, rok: int) -> date:
    # Reguła liczy od 1 stycznia, a w roku rozpoczęcia od dnia rozpoczęcia, bo wcześniej działalności nie było.
    rozpoczecie = _rozpoczecie(k, rok)
    return date(rok, 1, 1) if rozpoczecie is None else rozpoczecie


def _rozpoczecie(k: Kontekst, rok: int) -> date | None:
    # Początek działalności liczy się tylko wtedy, gdy przypada w pytanym roku.
    poczatek = poczatek_dzialalnosci(k)
    return poczatek if poczatek.year == rok else None


def _stosuje(obliczenie: Obliczenie) -> bool:
    return obliczenie.ustalenie("stosuje").wartosc is True


def _odpowiedz(wartosc: str) -> bool:
    if wartosc == WARTOSC_STOSUJE:
        return True
    if wartosc == WARTOSC_NIE_STOSUJE:
        return False
    raise ValueError(f"Nieznana odpowiedź o metodzie kasowej: {wartosc}.")


def _brak_daty() -> Odmowa:
    return Odmowa(
        kod="pit.kasowa_brak_daty",
        komunikat="Brakuje dnia złożenia pisma.",
        co_dalej="Wpisz datę złożenia oświadczenia albo rezygnacji.",
        pole="data_pisma",
    )
