"""Usługa wystąpienia wspólnika ze spółki cywilnej: kontrola, podgląd, zapis, odczyt kwot i cofnięcie wystąpienia.

Kontrola jest jedna dla podglądu i zapisu, więc podgląd odmawia tego samego co zapis. Odczyty nic nie zapisują.
Wspólnik jest wskazany przez `wspolnik.id` okna, ale kwoty i skład wiąże z osobą, żeby stary numer okna dalej działał.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen import baza_osoby, usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import UdzialWspolnika, UstawWspolnikow, WierszWspolnika
from eliczydlo.moduly.rdzen.dane_wystapienie import (
    CofnijWystapienie,
    DaneWystapienia,
    KwotyWystapienia,
    PodgladWystapienia,
    Wystap,
    WynikWystapienia,
)
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana
from eliczydlo.moduly.rdzen.reguly_wystapienie import WYSTAPIENIE_WSPOLNIKA
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

RODZAJ_PRZYCHODU = "rdzen.wystapienie_przychod"
RODZAJ_DOCHODU = "rdzen.wystapienie_dochod"
KOD_WYPLATY = "wyplata"
ZRODLO_WYSTAPIENIA = "wystapienie"

UWAGA_JEDEN_WSPOLNIK = (
    "Został jeden wspólnik. Zapisz koniec działalności spółki. Zrób to w operacji rdzen.dzialalnosc_zakoncz."
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.kwota_ujemna",
    "rdzen.wystapienie_raty",
    "rdzen.wystapienie_z_przyszlosci",
    "rdzen.wystapienie_przed_koncem",
    "rdzen.wystapienie_sklad",
)

# Brak reguły na ryczałcie wskazuje wspólnika w polu formularza, a tabela reguły nie ma pola.
_POLE_BRAKU: dict[str, str] = {"rdzen.wystapienie_ryczalt": "wspolnik_id"}


@dataclass(frozen=True, slots=True)
class _Wejscie:
    osoba_id: int
    # Koniec okna wspólnika z bazy, `None` gdy okno trwa bez końca.
    okno_do: date | None


@dataclass(frozen=True, slots=True)
class _Sklad:
    # Nowy skład od dnia po ostatnim dniu wspólnika. `None`, gdy skład się nie zmienia.
    ustaw: UstawWspolnikow | None
    # Czy zamknąć samo okno odchodzącego, gdy zostaje jeden wspólnik.
    zamknij: bool
    uwagi: tuple[str, ...]


def podglad_wystap(k: Kontekst, p: Wystap) -> PodgladWystapienia:
    wejscie = _sprawdz(k, p)
    sklad = _sklad(k, p, wejscie)
    obliczenie = _licz(k, p)
    dane = usluga_osoby.osoba(k, wejscie.osoba_id)
    return PodgladWystapienia(
        skutki=_skutki(k, sklad),
        osoba=f"{dane.imie} {dane.nazwisko}",
        ostatni_dzien=p.ostatni_dzien,
        dzien_otrzymania=p.dzien_otrzymania,
        przychod=obliczenie.kwota("przychod").wartosc,
        dochod=obliczenie.kwota("dochod").wartosc,
        pozostali=p.pozostali,
    )


def wystap(k: Kontekst, p: Wystap) -> WynikWystapienia:
    wejscie = _sprawdz(k, p)
    sklad = _sklad(k, p, wejscie)
    obliczenie = _licz(k, p)
    przychod = obliczenie.kwota("przychod").wartosc
    dochod = obliczenie.kwota("dochod").wartosc
    okres = Okres(p.dzien_otrzymania, p.dzien_otrzymania)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.wspolnik_wystapil")
        usluga_zapisy.wpisz_kwote(k, RODZAJ_PRZYCHODU, KOD_WYPLATY, okres, przychod, ZRODLO_WYSTAPIENIA, wejscie.osoba_id)
        usluga_zapisy.wpisz_kwote(k, RODZAJ_DOCHODU, KOD_WYPLATY, okres, dochod, ZRODLO_WYSTAPIENIA, wejscie.osoba_id)
        if sklad.ustaw is not None:
            usluga_osoby.ustaw_wspolnikow(k, sklad.ustaw)
        elif sklad.zamknij:
            usluga_osoby.zamknij_okno_wspolnika(k, p.wspolnik_id, p.ostatni_dzien)
        dziennik.zapisz(
            k,
            "rdzen.wspolnik_wystapil",
            "wspolnik",
            int(p.wspolnik_id),
            None,
            KwotyWystapienia(dzien=p.dzien_otrzymania, przychod=przychod, dochod=dochod),
        )
    return WynikWystapienia(obliczenie=obliczenie, przychod=przychod, dochod=dochod, uwagi=sklad.uwagi)


def wystapienie(k: Kontekst, wspolnik_id: str, rok: int) -> KwotyWystapienia | None:
    osoba_id = _osoba_wspolnika(k, wspolnik_id)
    okres = Okres.rok(rok)
    przychody = usluga_zapisy.kwoty_wpisane(k, RODZAJ_PRZYCHODU, okres, osoba_id)
    dochody = usluga_zapisy.kwoty_wpisane(k, RODZAJ_DOCHODU, okres, osoba_id)
    if not przychody and not dochody:
        return None
    if len(przychody) != 1 or len(dochody) != 1:
        # Program nie zapisuje dwóch wypłat w roku, więc dwa wiersze to błąd zapisu.
        raise ValueError("Wystąpienie w roku ma jeden wiersz przychodu i jeden dochodu; inaczej to błąd programu.")
    return KwotyWystapienia(
        dzien=przychody[0].okres.od,
        przychod=przychody[0].kwota,
        dochod=dochody[0].kwota,
    )


def cofnij_wystapienie(k: Kontekst, p: CofnijWystapienie) -> None:
    okno = _wiersz_okna(k, p.wspolnik_id)
    if okno["do"] is None:
        raise _brak_wystapienia()
    ostatni = date.fromisoformat(okno["do"])
    osoba_id = _osoba_wspolnika(k, p.wspolnik_id)
    # Późniejsze okno tej osoby wyznacza skład po wystąpieniu, więc cofnięcie starego numeru by go zepsuło.
    if baza_osoby.okno_po_dniu(k.conn, osoba_id, ostatni):
        raise _jest_pozniejsze_okno()
    przychod, dochod = _kwoty_od(k, osoba_id, ostatni)
    # Odchodzący wraca na okno, które wystąpienie zamknęło. Udziały wracają tylko pozostałym od dnia po ostatnim.
    pozostali = tuple(_udzial(wiersz) for wiersz in usluga_osoby.wspolnicy(k, ostatni) if wiersz.osoba_id != osoba_id)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.wystapienie_cofnij")
        usluga_zapisy.cofnij_kwote(k, przychod.id, p.powod)
        usluga_zapisy.cofnij_kwote(k, dochod.id, p.powod)
        usluga_osoby.otworz_okno_wspolnika(k, p.wspolnik_id)
        usluga_osoby.przywroc_udzialy(k, dzien_po(ostatni), pozostali)
        dziennik.zapisz(
            k,
            "rdzen.wystapienie_cofnij",
            "wspolnik",
            int(p.wspolnik_id),
            KwotyWystapienia(dzien=przychod.okres.od, przychod=przychod.kwota, dochod=dochod.kwota),
            None,
            powod=p.powod,
        )


def _sprawdz(k: Kontekst, p: Wystap) -> _Wejscie:
    # Kolejność jak w opisie kroku: spółka, wspólnik, raty, daty, kwoty.
    dostepnosc = usluga_osoby.dostepnosc_spolki_cywilnej(k, p.ostatni_dzien)
    if dostepnosc.odmowa is not None:
        raise Odmowa(dostepnosc.odmowa.kod, dostepnosc.odmowa.komunikat, dostepnosc.odmowa.co_dalej)
    okno = _wiersz_okna(k, p.wspolnik_id)
    od = date.fromisoformat(okno["od"])
    do = None if okno["do"] is None else date.fromisoformat(okno["do"])
    if not Okno(od, do).zawiera(p.ostatni_dzien):
        raise _wspolnika_nie_ma()
    osoba_id = _osoba_wspolnika(k, p.wspolnik_id)
    okres_roku = Okres.rok(p.dzien_otrzymania.year)
    if not p.jedna_wyplata or usluga_zapisy.kwoty_wpisane(k, RODZAJ_PRZYCHODU, okres_roku, osoba_id):
        raise Odmowa(
            "rdzen.wystapienie_raty",
            "Program liczy jedną wypłatę.",
            "Policz raty z księgowym.",
            pole="jedna_wyplata",
        )
    if p.dzien_otrzymania > k.zegar.dzis():
        raise Odmowa(
            "rdzen.wystapienie_z_przyszlosci",
            "Pieniądze nie zostały jeszcze wypłacone.",
            "Zmień teraz skład spółki, a wystąpienie zapisz po wypłacie.",
            pole="dzien_otrzymania",
        )
    if p.dzien_otrzymania < p.ostatni_dzien:
        raise Odmowa(
            "rdzen.wystapienie_przed_koncem",
            "Wypłata jest wcześniejsza niż ostatni dzień wspólnika.",
            "Sprawdź obie daty.",
            pole="dzien_otrzymania",
        )
    return _Wejscie(osoba_id=osoba_id, okno_do=do)


def _sklad(k: Kontekst, p: Wystap, wejscie: _Wejscie) -> _Sklad:
    zostaja = tuple(
        wiersz
        for wiersz in usluga_osoby.wspolnicy(k, dzien_po(p.ostatni_dzien))
        if wiersz.osoba_id != wejscie.osoba_id
    )
    uwagi = (UWAGA_JEDEN_WSPOLNIK,) if len(zostaja) == 1 else ()
    zamkniete = wejscie.okno_do == p.ostatni_dzien
    if zamkniete or len(zostaja) < 2:
        # Skład zmieniono wcześniej albo zostaje jeden wspólnik, więc lista pozostałych musi być pusta.
        if p.pozostali:
            raise _sklad_zapisany()
        return _Sklad(ustaw=None, zamknij=not zamkniete, uwagi=uwagi)
    if any(udzial.osoba_id == wejscie.osoba_id for udzial in p.pozostali):
        raise _sklad_zapisany()
    ustaw = UstawWspolnikow(od=dzien_po(p.ostatni_dzien), wspolnicy=p.pozostali)
    usluga_osoby._sprawdz_sklad(k, ustaw)
    return _Sklad(ustaw=ustaw, zamknij=False, uwagi=())


def _licz(k: Kontekst, p: Wystap) -> Obliczenie:
    dane = DaneWystapienia(
        srodki=p.srodki,
        nadwyzka=p.nadwyzka,
        wyplaty=p.wyplaty,
        wydatki_niekosztowe=p.wydatki_niekosztowe,
        wydatki_na_udzial=p.wydatki_na_udzial,
    )
    cechy = k.firma.cechy_wspolnika(p.wspolnik_id, p.ostatni_dzien)
    try:
        return policz(WYSTAPIENIE_WSPOLNIKA, dane, cechy=cechy, na_dzien=p.dzien_otrzymania, przepisy=k.przepisy)
    except Odmowa as blad:
        if blad.kod in _POLE_BRAKU:
            raise blad.z_polem(_POLE_BRAKU[blad.kod]) from None
        raise


def _skutki(k: Kontekst, sklad: _Sklad) -> tuple[str, ...]:
    skutki = ["Przychód i dochód zapiszą się na dzień otrzymania pieniędzy."]
    if sklad.ustaw is not None:
        nazwy = []
        for udzial in sklad.ustaw.wspolnicy:
            dane = usluga_osoby.osoba(k, udzial.osoba_id)
            nazwy.append(f"{dane.imie} {dane.nazwisko} {udzial.licznik}/{udzial.mianownik}")
        skutki.append(f"Od {sklad.ustaw.od:%d.%m.%Y} skład wspólników: {', '.join(nazwy)}.")
    elif sklad.zamknij:
        skutki.append("Okno wspólnika kończy się w dniu wystąpienia.")
    return tuple(skutki)


def _kwoty_od(k: Kontekst, osoba_id: int, ostatni: date) -> tuple[KwotaWpisana, KwotaWpisana]:
    # Wystąpienie otrzymane po ostatnim dniu wspólnika; wcześniejsze wiersze innych wystąpień nie wchodzą.
    zakres = Okres(ostatni, date.max)
    przychody = usluga_zapisy.kwoty_wpisane(k, RODZAJ_PRZYCHODU, zakres, osoba_id)
    if not przychody:
        raise _brak_wystapienia()
    przychod = min(przychody, key=lambda kwota: kwota.okres.od)
    pasujace = [kwota for kwota in usluga_zapisy.kwoty_wpisane(k, RODZAJ_DOCHODU, zakres, osoba_id) if kwota.okres.od == przychod.okres.od]
    if len(pasujace) != 1:
        raise ValueError("Przychód wystąpienia bez jednego dochodu tego samego dnia to błąd programu.")
    return przychod, pasujace[0]


def _osoba_wspolnika(k: Kontekst, wspolnik_id: str) -> int:
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        raise ValueError("Wspólnik bez osoby to błąd programu, bo wystąpienie wiąże kwoty z osobą.")
    return osoba_id


def _wiersz_okna(k: Kontekst, wspolnik_id: str) -> sqlite3.Row:
    try:
        wiersz = baza_osoby.wspolnik_wiersz(k.conn, int(wspolnik_id))
    except ValueError:
        raise _wspolnika_nie_ma() from None
    if wiersz is None:
        raise _wspolnika_nie_ma()
    return wiersz


def _udzial(wiersz: WierszWspolnika) -> UdzialWspolnika:
    if wiersz.osoba_id is None:
        raise ValueError("Wspólnik bez osoby to błąd programu.")
    return UdzialWspolnika(osoba_id=wiersz.osoba_id, licznik=wiersz.licznik, mianownik=wiersz.mianownik, forma=wiersz.forma)


def _wspolnika_nie_ma() -> Odmowa:
    return Odmowa(
        "rdzen.wspolnika_nie_ma",
        "W tym dniu ta osoba nie jest wspólnikiem.",
        "Wybierz wspólnika albo popraw datę.",
        pole="wspolnik_id",
    )


def _brak_wystapienia() -> Odmowa:
    return Odmowa(
        "rdzen.wpisu_nie_ma",
        "Nie ma czynnego wystąpienia tego wspólnika.",
        "Wybierz wystąpienie z listy.",
        pole="wspolnik_id",
    )


def _jest_pozniejsze_okno() -> Odmowa:
    return Odmowa(
        "rdzen.wystapienie_pozniejsze_okno",
        "Wspólnik ma późniejsze okno, więc cofnięcie tego wystąpienia zmieniłoby skład po nim.",
        "Najpierw popraw albo cofnij późniejszą zmianę składu tego wspólnika.",
        pole="wspolnik_id",
    )


def _sklad_zapisany() -> Odmowa:
    return Odmowa(
        "rdzen.wystapienie_sklad",
        "Ten skład wspólników jest już zapisany albo został jeden wspólnik.",
        "Zostaw listę pustą.",
        pole="pozostali",
    )
