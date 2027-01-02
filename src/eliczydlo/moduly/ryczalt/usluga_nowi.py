"""Usługa zwolnienia nowych podatników: składa dane reguły z ewidencji, kursów i oświadczenia, zapisuje oświadczenie.

Nic nie liczy poza regułą `NOWI`. Oświadczenie to wpis rdzenia z odpowiedziami w JSON, a majątek to kwota rdzenia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_firma as rdzen_firma
from eliczydlo.moduly.rdzen import usluga_kurs as rdzen_kurs
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.moduly.ryczalt import usluga_podatnik, usluga_ustalenia
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_nowi import (
    DaneNowych,
    OdpowiedziNowych,
    PokazNowych,
    WynikNowych,
    WynikZapisuNowych,
    ZapiszNowych,
)
from eliczydlo.moduly.ryczalt.dane_podatnik import PytaniePrzychodu
from eliczydlo.moduly.ryczalt.reguly_nowi import NOWI
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = ("ryczalt.nowi_zapisane", "ryczalt.sposob_brak")

# Oświadczenie i majątek idą pod jednym rodzajem, bo oba dotyczą tego samego zwolnienia za rok.
RODZAJ_NOWYCH = "ryczalt.nowi"
KOD_OSWIADCZENIA = "zwolnienie"
KOD_MAJATKU = "majatek"
# Etykieta zapisu wpisanego przez użytkownika, jak w innych wpisach kwot rdzenia.
ZRODLO_ZAPISU = "ręcznie"


def sprawdz_nowych(k: Kontekst, rok: int, wspolnik_id: str | None) -> Obliczenie:
    dzien = date(rok, 1, 1)
    dane = _dane(k, rok, wspolnik_id)
    return policz(NOWI, dane, cechy=_cechy(k, wspolnik_id, dzien), na_dzien=dzien, przepisy=k.przepisy)


def zwolnienie_nowych_roku(k: Kontekst, rok: int, wspolnik_id: str | None) -> bool:
    # Bez zapisanego oświadczenia reguły nie liczy się wcale, bo zwolnienia z nim nie ma.
    if _oswiadczenie(k, rok, wspolnik_id) is None:
        return False
    return sprawdz_nowych(k, rok, wspolnik_id).ustalenie("prawo").wartosc is True


def pokaz_nowych(k: Kontekst, p: PokazNowych) -> WynikNowych:
    prawo = sprawdz_nowych(k, p.rok, p.wspolnik_id).ustalenie("prawo").wartosc is True
    if prawo:
        zdanie = f"Zwolnienie nowych podatników za {p.rok} rok przysługuje."
    else:
        zdanie = f"Zwolnienie nowych podatników za {p.rok} rok nie przysługuje."
    return WynikNowych(prawo=prawo, zdanie=zdanie)


def zapisz_nowych(k: Kontekst, p: ZapiszNowych) -> WynikZapisuNowych:
    odpowiedzi = _odpowiedzi(p)
    okres = Okres.rok(p.rok)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    # Oba wpisy idą w jednej transakcji, żeby oświadczenie nigdy nie zostało bez majątku.
    with transakcja(k.conn):
        if _oswiadczenie(k, p.rok, p.wspolnik_id) is not None:
            raise Odmowa(
                "ryczalt.nowi_zapisane",
                f"Oświadczenie za {p.rok} rok jest już zapisane.",
                "Cofnij wpis, zanim zapiszesz go ponownie.",
                pole="rok",
            )
        rdzen_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_NOWYCH, KOD_OSWIADCZENIA, okres, do_json(odpowiedzi), p.dzien_oswiadczenia, osoba_id
        )
        rdzen_zapisy.wpisz_kwote(k, RODZAJ_NOWYCH, KOD_MAJATKU, okres, p.majatek, ZRODLO_ZAPISU, osoba_id)
    return WynikZapisuNowych(zdanie=f"Zapisano oświadczenie o zwolnieniu nowych podatników za {p.rok} rok.")


def _dane(k: Kontekst, rok: int, wspolnik_id: str | None) -> DaneNowych:
    okres = Okres.rok(rok)
    sposob = usluga_ustalenia.sposob_wplat(k, rok, wspolnik_id)
    if sposob is None:
        raise Odmowa(
            "ryczalt.sposob_brak",
            f"Nie ustalono sposobu wpłat ryczałtu za {rok} rok.",
            "Zapisz sposób wpłat za ten rok.",
            pole="rok",
        )
    osoba_id = rdzen_osoby.osoba_wspolnika(k, wspolnik_id)
    start = rdzen_firma.poczatek_dzialalnosci(k)
    wpis = _oswiadczenie(k, rok, wspolnik_id)
    odpowiedzi = None if wpis is None else z_json(OdpowiedziNowych, wpis.wartosc)
    return DaneNowych(
        rok=okres,
        sposob=sposob,
        rozpoczecie=start,
        pierwszy_raz=None if odpowiedzi is None else odpowiedzi.pierwszy_raz,
        maly_przedsiebiorca=None if odpowiedzi is None else odpowiedzi.maly_przedsiebiorca,
        przychod=_przychod_przed_rokiem(k, start, rok, wspolnik_id),
        kurs_przychodu=_kurs_eur(k, date(start.year - 1, 12, 31)),
        etaty=() if odpowiedzi is None else odpowiedzi.etaty,
        majatek=_majatek(k, okres, osoba_id),
        kurs_majatku=_kurs_eur(k, date(rok - 1, 12, 31)),
        dzien_oswiadczenia=None if wpis is None else wpis.data_oswiadczenia,
    )


def _odpowiedzi(p: ZapiszNowych) -> OdpowiedziNowych:
    # Oświadczenie bez odpowiedzi albo z ujemną kwotą nie może trafić do rdzenia.
    if p.pierwszy_raz is None:
        raise Odmowa(
            "ryczalt.nowi_brak_odpowiedzi",
            "Brakuje odpowiedzi o warunkach zwolnienia.",
            "Uzupełnij zaznaczone pole.",
            pole="pierwszy_raz",
        )
    if p.maly_przedsiebiorca is None:
        raise Odmowa(
            "ryczalt.nowi_brak_odpowiedzi",
            "Brakuje odpowiedzi o warunkach zwolnienia.",
            "Uzupełnij zaznaczone pole.",
            pole="maly_przedsiebiorca",
        )
    if p.majatek < 0:
        raise Odmowa("ryczalt.kwota_ujemna", "Wartość majątku nie może być ujemna.", "Popraw kwotę.", pole="majatek")
    if any(etat < 0 for etat in p.etaty):
        raise Odmowa("ryczalt.kwota_ujemna", "Liczba etatów nie może być ujemna.", "Popraw liczbę etatów.", pole="etaty")
    return OdpowiedziNowych(
        pierwszy_raz=p.pierwszy_raz,
        maly_przedsiebiorca=p.maly_przedsiebiorca,
        etaty=p.etaty,
        utrata=p.utrata,
    )


def _oswiadczenie(k: Kontekst, rok: int, wspolnik_id: str | None) -> Oswiadczenie | None:
    osoba_id = rdzen_osoby.osoba_wspolnika(k, wspolnik_id)
    return rdzen_zapisy.oswiadczenie(k, RODZAJ_NOWYCH, KOD_OSWIADCZENIA, Okres.rok(rok), osoba_id)


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _przychod_przed_rokiem(k: Kontekst, start: date, rok: int, wspolnik_id: str | None) -> Decimal:
    # Ewidencja czyta się po jednym roku, więc każdy rok od startu sumuje się osobno, bez miesięcy przed startem.
    suma = Decimal(0)
    for rok_wpisu in range(start.year, rok):
        od = date(rok_wpisu, start.month, 1) if rok_wpisu == start.year else date(rok_wpisu, 1, 1)
        przychody = usluga_podatnik.przychody_podatnika(
            k, PytaniePrzychodu(Okres(od, date(rok_wpisu, 12, 31)), wspolnik_id)
        )
        suma += sum(
            (czesc.przychod for czesc in przychody.czesci if czesc.zrodlo is ZrodloPrzychodu.DZIALALNOSC),
            Decimal(0),
        )
    return suma


def _kurs_eur(k: Kontekst, dzien: date) -> Decimal | None:
    try:
        return rdzen_kurs.kurs_nbp(k, "EUR", dzien).kurs
    except Odmowa as blad:
        # Brak kursu nie jest błędem usługi, bo reguła sama odmówi z ryczalt.brak_kursu.
        if blad.kod == "rdzen.brak_kursu":
            return None
        raise


def _majatek(k: Kontekst, okres: Okres, osoba_id: int | None) -> Decimal:
    for kwota in rdzen_zapisy.kwoty_wpisane(k, RODZAJ_NOWYCH, okres, osoba_id):
        if kwota.kod == KOD_MAJATKU:
            return kwota.kwota
    return Decimal(0)
