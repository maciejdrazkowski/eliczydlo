"""Usługa uchwał wspólników spółki z o.o.: podgląd, zapis, lista i cofnięcie uchwały.

Zapisy idą w transakcji razem z dziennikiem i obliczeniem. Odczyty nic nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta

from eliczydlo.moduly.ksiegi import usluga_okres
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.rdzen import baza_uchwaly as baza
from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_uchwaly import (
    CofnijUchwale,
    DaneUchwaly,
    ListaUchwal,
    PodgladUchwaly,
    PokazUchwaly,
    RodzajUchwaly,
    Uchwala,
    WierszUchwaly,
    ZapiszUchwale,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_uchwaly import W_UCHWALA
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie, zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_roku_obrotowego",
    "rdzen.uchwala_uzyta",
    "rdzen.uchwaly_nie_ma",
)

# Zatwierdzenie sprawozdania nie zapisuje daty w księgach, bo robi to osobny zapis, więc przypominamy o nim.
UWAGA_ZATWIERDZENIA = "Zapisz też zatwierdzenie sprawozdania w księgach."


def podglad_zapisz_uchwale(k: Kontekst, p: ZapiszUchwale) -> PodgladUchwaly:
    obliczenie = _licz(k, p)
    podjeta = _podjeta(obliczenie)
    skutki = ["Uchwała zostanie zapisana jako podjęta." if podjeta else "Uchwała zostanie zapisana jako niepodjęta."]
    if p.kwota is not None:
        skutki.append(f"Kwota dla wspólników: {kwota_tekst(p.kwota)} zł.")
    if p.rodzaj is RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA:
        skutki.append(UWAGA_ZATWIERDZENIA)
    return PodgladUchwaly(rodzaj=p.rodzaj, dzien=p.dzien, podjeta=podjeta, skutki=tuple(skutki))


def zapisz_uchwale(k: Kontekst, p: ZapiszUchwale) -> Uchwala:
    # Reguła liczy się przed zapisem, a jej odmowa wraca do użytkownika bez zmiany danych.
    obliczenie = _licz(k, p)
    podjeta = _podjeta(obliczenie)
    teraz = k.zegar.teraz()
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.uchwala_zapisz")
        obliczenie_id = zapisz_obliczenie(
            k.conn, obliczenie, rodzaj="rdzen.uchwala", okres=Okres(p.dzien, p.dzien), teraz=teraz
        )
        uchwala_id = baza.wstaw(k.conn, teraz, p, podjeta, obliczenie_id)
        dziennik.zapisz(k, "rdzen.uchwala_zapisz", baza.TABELA, uchwala_id, None, p)
    return uchwala(k, uchwala_id)


def uchwala(k: Kontekst, uchwala_id: int) -> Uchwala:
    rekord = baza.wczytaj(k.conn, uchwala_id)
    if rekord is None:
        raise _brak_uchwaly()
    obliczenie = wczytaj_obliczenie(k.conn, rekord.obliczenie_id)
    if obliczenie is None:
        raise ValueError("Uchwała bez śladu obliczenia to błąd programu.")
    return Uchwala(
        id=rekord.id,
        dzien=rekord.dzien,
        rodzaj=rekord.rodzaj,
        tryb=rekord.tryb,
        forma=rekord.forma,
        tresc=rekord.tresc,
        bilans=rekord.bilans,
        kwota=rekord.kwota,
        glosy_za=rekord.glosy_za,
        glosy_przeciw=rekord.glosy_przeciw,
        glosy_wstrzymane=rekord.glosy_wstrzymane,
        podjeta=rekord.podjeta,
        wpisano_do_ksiegi=rekord.wpisano_do_ksiegi,
        wycofano=rekord.wycofano,
        obliczenie=obliczenie,
    )


def uchwaly(k: Kontekst, rodzaj: RodzajUchwaly | None, okres: Okres) -> tuple[Uchwala, ...]:
    """Czynne uchwały z dnia w okresie, od najwcześniejszej. Cofnięte tu nie wchodzą."""
    wynik: list[Uchwala] = []
    for rekord in baza.czynne(k.conn):
        if not okres.od <= rekord.dzien <= okres.do:
            continue
        if rodzaj is not None and rekord.rodzaj is not rodzaj:
            continue
        wynik.append(uchwala(k, rekord.id))
    return tuple(wynik)


def lista_uchwal(k: Kontekst, p: PokazUchwaly) -> ListaUchwal:
    lista = uchwaly(k, None, Okres(date(p.rok, 1, 1), date(p.rok, 12, 31)))
    wiersze = tuple(
        WierszUchwaly(
            id=u.id,
            dzien=u.dzien,
            rodzaj=u.rodzaj,
            tryb=u.tryb,
            podjeta=u.podjeta,
            wpisano_do_ksiegi=u.wpisano_do_ksiegi,
        )
        for u in lista
    )
    uwagi = (UWAGA_ZATWIERDZENIA,) if any(u.rodzaj is RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA for u in lista) else ()
    return ListaUchwal(wiersze=wiersze, uwagi=uwagi)


def podglad_cofnij_uchwale(k: Kontekst, p: CofnijUchwale) -> PodgladUchwaly:
    rekord = _czynna(k, p.id)
    _sprawdz_uzycia(k, p.id)
    return PodgladUchwaly(
        rodzaj=rekord.rodzaj,
        dzien=rekord.dzien,
        podjeta=rekord.podjeta,
        skutki=("Uchwała zniknie z listy i z sum.",),
    )


def cofnij_uchwale(k: Kontekst, p: CofnijUchwale) -> Uchwala:
    przed = _czynna(k, p.id)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.uchwala_cofnij")
        _sprawdz_uzycia(k, p.id)
        baza.cofnij_uchwale(k.conn, k.zegar.teraz(), p.id, p.powod)
        dziennik.zapisz(k, "rdzen.uchwala_cofnij", baza.TABELA, p.id, przed, None, powod=p.powod)
    return uchwala(k, p.id)


def pokryty_rok(okres: Okres, okna: tuple[Okno, ...]) -> bool:
    """Czy okna zawieszenia przycięte do okresu pokrywają go od pierwszego dnia do ostatniego, bez dziur i nakładania."""
    oczekiwany = okres.od
    for okno in okna:
        od = max(okno.od, okres.od)
        do = okres.do if okno.do is None else min(okno.do, okres.do)
        if od != oczekiwany or do < od:
            return False
        oczekiwany = do + timedelta(days=1)
    return oczekiwany == okres.do + timedelta(days=1)


def _licz(k: Kontekst, p: ZapiszUchwale) -> Obliczenie:
    return policz(W_UCHWALA, _dane(k, p), cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)


def _dane(k: Kontekst, p: ZapiszUchwale) -> DaneUchwaly:
    rok_zawieszony: bool | None = None
    ksiegi_zamkniete: bool | None = None
    if p.rodzaj is RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE:
        rok = _rok_obrotowy(k, p.bilans)
        rok_zawieszony = pokryty_rok(rok.okres, usluga_dzialalnosc.zawieszenia(k, rok.okres))
        ksiegi_zamkniete = rok.zamkniety
    return DaneUchwaly(
        uchwala=p,
        umowa_z_wzorca=_umowa_z_wzorca(k),
        rok_zawieszony=rok_zawieszony,
        ksiegi_zamkniete=ksiegi_zamkniete,
    )


def _rok_obrotowy(k: Kontekst, bilans: date | None) -> OkresObrotowy:
    if bilans is not None:
        for rok in usluga_okres.okresy_obrotowe(k):
            if rok.okres.do == bilans:
                return rok
    raise Odmowa(
        "rdzen.brak_roku_obrotowego",
        "Nie ma roku obrotowego, który kończy się tego dnia.",
        "Sprawdź datę albo dodaj rok obrotowy.",
        pole="bilans",
    )


def _umowa_z_wzorca(k: Kontekst) -> bool:
    # Czynna umowa spółki jest jedna, bo drugą odrzuca zawiązanie, więc wystarczy sprawdzić wszystkie.
    return any(u.forma is FormaUmowy.S24 for u in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI))


def _podjeta(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("podjeta").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie podjęcia uchwały nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def _czynna(k: Kontekst, uchwala_id: int) -> baza.Rekord:
    rekord = baza.czynna(k.conn, uchwala_id)
    if rekord is None:
        raise _brak_uchwaly()
    return rekord


def _sprawdz_uzycia(k: Kontekst, uchwala_id: int) -> None:
    zapisy = baza.uzycia_uchwaly(k.conn, uchwala_id)
    if zapisy:
        raise Odmowa(
            "rdzen.uchwala_uzyta",
            f"Z tej uchwały korzystają inne zapisy: {', '.join(zapisy)}.",
            "Najpierw cofnij te zapisy.",
            pole="id",
        )


def _brak_uchwaly() -> Odmowa:
    return Odmowa(
        "rdzen.uchwaly_nie_ma",
        "Nie ma czynnej uchwały o tym numerze.",
        "Wybierz uchwałę z listy.",
        pole="id",
    )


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
