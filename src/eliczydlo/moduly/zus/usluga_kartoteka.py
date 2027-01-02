"""Usługa kartoteki składek właściciela: okresy ubezpieczenia, okresy wspólnika i ich zmiany, odczyty dla DRA."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_osoby import DaneOsoby, Rola
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.moduly.rdzen.usluga_kody import nazwa_kodu_tytulu
from eliczydlo.moduly.rdzen.usluga_osoby import osoby
from eliczydlo.moduly.rdzen.usluga_zapisy import cofnij_oswiadczenie, oswiadczenia, zapisz_oswiadczenie
from eliczydlo.moduly.zus import baza, usluga_zgloszenia
from eliczydlo.moduly.zus.dane_kartoteka import (
    OkresOsoby,
    OkresWspolnika,
    PodstawaEtatu,
    RodzajWspolnika,
    Skladka,
    SkutekZapisu,
    TytulSkladek,
    WynikZapisu,
    ZakonczOkres,
    ZapiszOkres,
    ZapiszOkresWspolnika,
    ZapiszPodstaweEtatu,
    ZapiszZlecenieObce,
    ZmianaPodstawy,
    ZlecenieObce,
    ZmienChorobowa,
    ZmienPodstaweZlecenia,
    WybierzTytul,
)
from eliczydlo.moduly.zus.dane_terminy import DaneChorobowego
from eliczydlo.moduly.zus.usluga_terminy import poczatek_chorobowego
from eliczydlo.moduly.zus.usluga_zaplata import SkutekZmiany, skutek_zmiany
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

# Kody tytułu, przy których chorobowe od stycznia liczy się jak dla Małego ZUS Plus.
_KODY_MZP = ("0590", "0592")
_TABELA_OKRESU = "okres_ubezpieczenia"
_TABELA_OKRESU_WSPOLNIKA = "okres_wspolnika"
_TABELA_CHOROBOWEJ = "okres_wspolnika_chorobowa"
_TABELA_TYTULU = "okres_wspolnika_tytul"
_OPERACJA_ZAPISU = "zus.okres_zapisz"
_OPERACJA_KONCA = "zus.okres_zakoncz"
_OPERACJA_WSPOLNIKA = "zus.okres_wspolnika_zapisz"
_OPERACJA_CHOROBOWEJ = "zus.okres_wspolnika_chorobowa_zmien"
_OPERACJA_TYTULU = "zus.okres_wspolnika_tytul_wybierz"


@dataclass(frozen=True, slots=True)
class _Okres:
    # Wartości po sprawdzeniu, w tej postaci trafiają do zapisu i do podglądu.
    osoba_id: int
    kod_tytulu: str
    od: date
    do: date | None
    zgloszono: date | None
    zakres: tuple[Skladka, ...]
    podstawa: Decimal | None
    wspolpracuje_z: int | None
    stary: OkresOsoby | None
    podglad: SkutekZapisu


def okresy(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[OkresOsoby, ...]:
    return baza.okresy_osoby(k.conn, osoba_id, okres)


def wspolpracujacy(k: Kontekst, osoba_id: int, miesiac: Okres) -> tuple[int, ...]:
    if baza.bez_platnika_w_miesiacu(k.conn, miesiac):
        raise Odmowa(
            "zus.brak_wspolnika_wspolpracujacej",
            "Nie wskazano, z którym wspólnikiem ta osoba współpracuje.",
            "Popraw okres tej osoby i wybierz wspólnika.",
            pole="wspolpracuje_z",
        )
    return baza.osoby_wspolpracujace(k.conn, osoba_id, miesiac)


def okresy_wspolnika(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[OkresWspolnika, ...]:
    return baza.okresy_wspolnika(k.conn, osoba_id, okres)


def chorobowa_wspolnika(k: Kontekst, okres_wspolnika_id: int, dzien: date) -> bool | None:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_wspolnika_id)
    if okres is None or not _w_okresie(okres.od, okres.do, dzien):
        return None
    zmiana = baza.ostatnia_zmiana_chorobowej(k.conn, okres_wspolnika_id, dzien)
    return okres.chorobowa if zmiana is None else zmiana


def tytul_wspolnika(k: Kontekst, okres_wspolnika_id: int, dzien: date) -> TytulSkladek | None:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_wspolnika_id)
    if okres is None or not _w_okresie(okres.od, okres.do, dzien):
        return None
    return baza.ostatni_tytul(k.conn, okres_wspolnika_id, dzien)


def podstawa_etatu(k: Kontekst, osoba_id: int, miesiac: Okres) -> Decimal | None:
    grosze = baza.podstawa_etatu_gr(k.conn, osoba_id, miesiac.od)
    return None if grosze is None else z_groszy(grosze)


def podglad_zapisz_okres(k: Kontekst, p: ZapiszOkres) -> SkutekZapisu:
    return _przygotuj_okres(k, p).podglad


def zapisz_okres(k: Kontekst, p: ZapiszOkres) -> WynikZapisu:
    przygotowany = _przygotuj_okres(k, p)
    potwierdzenie.sprawdz(k, przygotowany.podglad)
    teraz = k.zegar.teraz()
    with _odmowy_bazy(), transakcja(k.conn):
        if p.id is None:
            okres_id = baza.dodaj_okres(
                k.conn,
                osoba_id=przygotowany.osoba_id,
                kod_tytulu=przygotowany.kod_tytulu,
                od=przygotowany.od,
                do=przygotowany.do,
                zgloszono=przygotowany.zgloszono,
                podstawa_zdrowotnej=p.podstawa_zdrowotnej,
                podstawa_gr=_grosze(przygotowany.podstawa),
                wspolpracuje_z=przygotowany.wspolpracuje_z,
                teraz=teraz,
            )
        else:
            okres_id = p.id
            baza.popraw_okres(
                k.conn,
                okres_id,
                osoba_id=przygotowany.osoba_id,
                kod_tytulu=przygotowany.kod_tytulu,
                od=przygotowany.od,
                do=przygotowany.do,
                zgloszono=przygotowany.zgloszono,
                podstawa_zdrowotnej=p.podstawa_zdrowotnej,
                podstawa_gr=_grosze(przygotowany.podstawa),
                wspolpracuje_z=przygotowany.wspolpracuje_z,
            )
            baza.wycofaj_zakres(k.conn, okres_id, teraz)
        for skladka in przygotowany.zakres:
            baza.dodaj_zakres(k.conn, okres_id, skladka, teraz)
        po = baza.wczytaj_okres(k.conn, okres_id)
        dziennik.zapisz(k, _OPERACJA_ZAPISU, _TABELA_OKRESU, okres_id, przygotowany.stary, po)
    return WynikZapisu(okres_id, przygotowany.podglad.do_korekty, przygotowany.podglad.uwagi)


def podglad_zakoncz_okres(k: Kontekst, p: ZakonczOkres) -> SkutekZapisu:
    stary = _wymagany_okres(k, p.okres_id)
    osoba = _sprawdz_osobe(k, stary.osoba_id)
    _sprawdz_nakladanie(k, osoba, stary.id, stary.od, p.do)
    skutek = _skutek(k, stary.osoba_id, stary.od, p.do, stary)
    return SkutekZapisu(
        id=stary.id,
        przed=_opis_okresu(stary.od, stary.do, stary.kod_tytulu, stary.zakres, stary.podstawa_deklarowana),
        po=_opis_okresu(stary.od, p.do, stary.kod_tytulu, stary.zakres, stary.podstawa_deklarowana),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zakoncz_okres(k: Kontekst, p: ZakonczOkres) -> WynikZapisu:
    podglad = podglad_zakoncz_okres(k, p)
    potwierdzenie.sprawdz(k, podglad)
    with _odmowy_bazy(), transakcja(k.conn):
        przed = baza.wczytaj_okres(k.conn, p.okres_id)
        baza.ustaw_koniec_okresu(k.conn, p.okres_id, p.do)
        po = baza.wczytaj_okres(k.conn, p.okres_id)
        dziennik.zapisz(k, _OPERACJA_KONCA, _TABELA_OKRESU, p.okres_id, przed, po)
    return WynikZapisu(p.okres_id, podglad.do_korekty, podglad.uwagi)


def podglad_zapisz_okres_wspolnika(k: Kontekst, p: ZapiszOkresWspolnika) -> SkutekZapisu:
    osoba = _sprawdz_osobe(k, p.osoba_id)
    # Zgłoszony okres ma zostać w spokoju, dopóki złożenie nie zostanie cofnięte.
    if p.id is not None and usluga_zgloszenia.zgloszenie_zlozone(k, p.id):
        raise Odmowa(
            "zus.okres_zgloszony",
            "Ten okres zgłoszono już do ZUS.",
            "Cofnij odnotowane zgłoszenie, a potem popraw okres.",
            pole="okres_wspolnika_id",
        )
    if p.trwa == (p.do is not None):
        # Wybór jest jawny: albo dzień wykreślenia, albo trwa. Brak obu i podanie obu odmawia.
        raise Odmowa(
            "zus.wspolnik_koniec_okresu",
            "Podaj dzień wykreślenia albo zaznacz, że okres nadal trwa.",
            "Wybierz jedno z dwóch.",
            pole="do",
        )
    do = None if p.trwa else p.do
    if p.kod_tytulu is not None:
        _sprawdz_kod(k, p.kod_tytulu, do)
    if p.chorobowa is True:
        _sprawdz_zgloszenie_chorobowego(k, kod=p.kod_tytulu or "", od=p.od, zgloszono=p.zgloszono)
    _sprawdz_nakladanie_wspolnika(k, osoba, p.id, p.rodzaj, p.od, do)
    stary = None if p.id is None else _wymagany_okres_wspolnika(k, p.id)
    podstawa = _podstawa(p.zmiana_podstawy, p.podstawa_deklarowana, None if stary is None else stary.podstawa_deklarowana)
    skutek = _skutek(k, p.osoba_id, p.od, do, None)
    return SkutekZapisu(
        id=p.id,
        przed="brak okresu" if stary is None else _opis_okresu_wspolnika(stary),
        po=_opis_okresu(p.od, do, p.kod_tytulu or "", (), podstawa),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zapisz_okres_wspolnika(k: Kontekst, p: ZapiszOkresWspolnika) -> WynikZapisu:
    podglad = podglad_zapisz_okres_wspolnika(k, p)
    potwierdzenie.sprawdz(k, podglad)
    do = None if p.trwa else p.do
    podstawa = _podstawa(
        p.zmiana_podstawy,
        p.podstawa_deklarowana,
        None if p.id is None else _wymagany_okres_wspolnika(k, p.id).podstawa_deklarowana,
    )
    teraz = k.zegar.teraz()
    with _odmowy_bazy(), transakcja(k.conn):
        przed = None if p.id is None else baza.wczytaj_okres_wspolnika(k.conn, p.id)
        if p.id is None:
            okres_id = baza.dodaj_okres_wspolnika(
                k.conn,
                osoba_id=p.osoba_id,
                rodzaj=p.rodzaj,
                kod_tytulu=p.kod_tytulu,
                od=p.od,
                do=do,
                zgloszono=p.zgloszono,
                chorobowa=p.chorobowa,
                wniosek_er=p.wniosek_er,
                podstawa_gr=_grosze(podstawa),
                teraz=teraz,
            )
        else:
            okres_id = p.id
            baza.popraw_okres_wspolnika(
                k.conn,
                okres_id,
                osoba_id=p.osoba_id,
                rodzaj=p.rodzaj,
                kod_tytulu=p.kod_tytulu,
                od=p.od,
                do=do,
                zgloszono=p.zgloszono,
                chorobowa=p.chorobowa,
                wniosek_er=p.wniosek_er,
                podstawa_gr=_grosze(podstawa),
            )
        po = baza.wczytaj_okres_wspolnika(k.conn, okres_id)
        dziennik.zapisz(k, _OPERACJA_WSPOLNIKA, _TABELA_OKRESU_WSPOLNIKA, okres_id, przed, po)
    return WynikZapisu(okres_id, podglad.do_korekty, podglad.uwagi)


def podglad_zmien_chorobowa(k: Kontekst, p: ZmienChorobowa) -> SkutekZapisu:
    okres = _wymagany_okres_wspolnika(k, p.okres_wspolnika_id)
    _sprawdz_pierwszy_dzien(p.od)
    skutek = _skutek(k, okres.osoba_id, p.od, okres.do, None)
    return SkutekZapisu(
        id=None,
        przed=_opis_chorobowej(k, okres, p.od),
        po="chorobowe" if p.chorobowa else "bez chorobowego",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zmien_chorobowa(k: Kontekst, p: ZmienChorobowa) -> WynikZapisu:
    podglad = podglad_zmien_chorobowa(k, p)
    potwierdzenie.sprawdz(k, podglad)
    teraz = k.zegar.teraz()
    with _odmowy_bazy(), transakcja(k.conn):
        zmiana_id = baza.dodaj_zmiane_chorobowej(k.conn, p.okres_wspolnika_id, p.od, p.chorobowa, teraz)
        dziennik.zapisz(k, _OPERACJA_CHOROBOWEJ, _TABELA_CHOROBOWEJ, zmiana_id, None, p)
    return WynikZapisu(zmiana_id, podglad.do_korekty, podglad.uwagi)


def podglad_wybierz_tytul(k: Kontekst, p: WybierzTytul) -> SkutekZapisu:
    okres = _wymagany_okres_wspolnika(k, p.okres_wspolnika_id)
    _sprawdz_pierwszy_dzien(p.od)
    skutek = _skutek(k, okres.osoba_id, p.od, okres.do, None)
    return SkutekZapisu(
        id=None,
        przed=_opis_tytulu(k, okres, p.od),
        po=_opis_tytulu_wartosci(p.tytul),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def wybierz_tytul(k: Kontekst, p: WybierzTytul) -> WynikZapisu:
    podglad = podglad_wybierz_tytul(k, p)
    potwierdzenie.sprawdz(k, podglad)
    teraz = k.zegar.teraz()
    with _odmowy_bazy(), transakcja(k.conn):
        tytul_id = baza.dodaj_zmiane_tytulu(k.conn, p.okres_wspolnika_id, p.od, p.tytul, teraz)
        dziennik.zapisz(k, _OPERACJA_TYTULU, _TABELA_TYTULU, tytul_id, None, p)
    return WynikZapisu(tytul_id, podglad.do_korekty, podglad.uwagi)


def _przygotuj_okres(k: Kontekst, p: ZapiszOkres) -> _Okres:
    osoba = _sprawdz_osobe(k, p.osoba_id)
    _sprawdz_kod(k, p.kod_tytulu, p.do)
    stary = None if p.id is None else _wymagany_okres(k, p.id)
    if Skladka.CHOROBOWE in p.zakres:
        _sprawdz_zgloszenie_chorobowego(k, kod=p.kod_tytulu, od=p.od, zgloszono=p.zgloszono)
    if p.rezygnacja_z_ulgi:
        _sprawdz_rezygnacje(p.od, p.zgloszono)
    _sprawdz_nakladanie(k, osoba, p.id, p.od, p.do)
    wspolpracuje = _wspolpracuje_z(k, osoba, p.wspolpracuje_z, p.od, p.do)
    podstawa = _podstawa(p.zmiana_podstawy, p.podstawa_deklarowana, None if stary is None else stary.podstawa_deklarowana)
    skutek = _skutek(k, p.osoba_id, p.od, p.do, stary)
    podglad = SkutekZapisu(
        id=p.id,
        przed="brak okresu" if stary is None else _opis_okresu(stary.od, stary.do, stary.kod_tytulu, stary.zakres, stary.podstawa_deklarowana),
        po=_opis_okresu(p.od, p.do, p.kod_tytulu, p.zakres, podstawa),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )
    return _Okres(
        osoba_id=p.osoba_id,
        kod_tytulu=p.kod_tytulu,
        od=p.od,
        do=p.do,
        zgloszono=p.zgloszono,
        zakres=p.zakres,
        podstawa=podstawa,
        wspolpracuje_z=wspolpracuje,
        stary=stary,
        podglad=podglad,
    )


def _sprawdz_osobe(k: Kontekst, osoba_id: int) -> DaneOsoby:
    for osoba in osoby(k, None):
        if osoba.id == osoba_id:
            return osoba
    raise Odmowa("zus.brak_osoby", "Nie ma takiej osoby w kartotece.", "Wybierz osobę z listy.", pole="osoba_id")


def _sprawdz_kod(k: Kontekst, kod: str, do: date | None) -> None:
    poprawny = len(kod) == 4 and all(znak in "0123456789" for znak in kod)
    if not poprawny or nazwa_kodu_tytulu(k, kod, _dzien_okresu(k, do)) is None:
        raise Odmowa(
            "zus.kod_tytulu",
            "Kod tytułu ma mieć cztery cyfry i być w wykazie.",
            "Wybierz kod z listy.",
            pole="kod_tytulu",
        )


def _sprawdz_zgloszenie_chorobowego(k: Kontekst, *, kod: str, od: date, zgloszono: date | None) -> None:
    if zgloszono is None:
        raise Odmowa(
            "zus.brak_dnia_zgloszenia",
            "Do chorobowego potrzebny jest dzień zgłoszenia do ZUS.",
            "Podaj dzień złożenia zgłoszenia.",
            pole="zgloszono",
        )
    dane = DaneChorobowego(
        powstanie=od,
        zlozono=zgloszono,
        wskazany_dzien=od,
        mzp_od_stycznia=kod in _KODY_MZP and od.month == 1,
    )
    chorobowe_od = poczatek_chorobowego(k, dane).ustalenie("chorobowe_od").wartosc
    if not isinstance(chorobowe_od, date):
        raise ValueError("Reguła początku chorobowego nie zwróciła dnia.")
    if chorobowe_od > od:
        raise Odmowa(
            "zus.chorobowe_przed_zgloszeniem",
            f"Zgłoszenie złożono po terminie, więc chorobowe zaczyna się {_dzien(chorobowe_od)}.",
            "Zapisz dwa okresy: do dnia poprzedniego bez chorobowego i od tego dnia z chorobowym.",
            pole="zgloszono",
        )


def _sprawdz_rezygnacje(od: date, zgloszono: date | None) -> None:
    # Rezygnacja z ulgi na start (SUS art. 18aa ust. 2) obejmuje dopiero od dnia zgłoszenia wniosku.
    if zgloszono is None:
        raise Odmowa(
            "zus.brak_dnia_zgloszenia",
            "Przy rezygnacji z ulgi na start potrzebny jest dzień zgłoszenia do ZUS.",
            "Podaj dzień złożenia zgłoszenia.",
            pole="zgloszono",
        )
    if od < zgloszono:
        raise Odmowa(
            "zus.objecie_przed_zgloszeniem",
            "Przy rezygnacji z ulgi na start ubezpieczenia nie mogą zacząć się przed zgłoszeniem.",
            "Podaj dzień zgłoszenia albo późniejszy.",
            pole="od",
        )


def _sprawdz_nakladanie(k: Kontekst, osoba: DaneOsoby, pomin_id: int | None, od: date, do: date | None) -> None:
    nachodzace = baza.nakladajace_okresy(k.conn, osoba.id, od, do, pomin_id)
    if nachodzace:
        inny = nachodzace[0]
        raise Odmowa(
            "zus.okres_nachodzi",
            f"Ten okres nachodzi na zapisany okres od {_dzien(inny.od)} do {_do_tekst(inny.do)}.",
            "Popraw daty albo wycofaj tamten wpis.",
            pole="od",
        )
    if osoba.rola is Rola.WLASCICIEL and k.firma.na_dzien(od).forma is Forma.JDG:
        if baza.drugi_wlasciciel_okresu(k.conn, osoba.id, od, do) is not None:
            raise Odmowa(
                "zus.drugi_wlasciciel",
                "Firma ma już właściciela z okresem ubezpieczenia w tych dniach.",
                "Zakończ okres poprzedniego właściciela albo wybierz tę osobę.",
                pole="osoba_id",
            )


def _sprawdz_nakladanie_wspolnika(
    k: Kontekst, osoba: DaneOsoby, pomin_id: int | None, rodzaj: RodzajWspolnika, od: date, do: date | None
) -> None:
    nachodzace = baza.nakladajace_okresy_wspolnika(k.conn, osoba.id, rodzaj, od, do, pomin_id)
    if nachodzace:
        inny = nachodzace[0]
        raise Odmowa(
            "zus.okres_nachodzi",
            f"Ten okres nachodzi na zapisany okres od {_dzien(inny.od)} do {_do_tekst(inny.do)}.",
            "Popraw daty albo wycofaj tamten wpis.",
            pole="od",
        )
    # Spółka cywilna ma wielu wspólników, więc kontroli drugiego właściciela nie ma.
    if rodzaj is RodzajWspolnika.JEDNOOSOBOWA_ZOO and k.firma.na_dzien(od).forma is Forma.SPOLKA_ZOO:
        if baza.drugi_jednoosobowa_zoo(k.conn, osoba.id, od, do) is not None:
            raise Odmowa(
                "zus.drugi_wlasciciel",
                "Firma ma już właściciela z okresem ubezpieczenia w tych dniach.",
                "Zakończ okres poprzedniego właściciela albo wybierz tę osobę.",
                pole="osoba_id",
            )


def _platnicy(k: Kontekst, od: date, do: date | None) -> tuple[int, ...]:
    # W JDG płatnikiem jest właściciel. W spółce płatnikiem jest każdy wspólnik, którego okno ma choć jeden wspólny dzień z okresem.
    # Zbiór osób jest unikalny, więc osoba z kilkoma oknami (zmiana udziału) liczy się raz.
    if k.firma.na_dzien(od).forma is Forma.JDG:
        return tuple(sorted(o.id for o in osoby(k, Rola.WLASCICIEL) if not o.wycofana))
    return baza.wspolnicy_nakladajace(k.conn, od, do)


def _wspolpracuje_z(k: Kontekst, osoba: DaneOsoby, wybrany: int | None, od: date, do: date | None) -> int | None:
    if osoba.rola is not Rola.OSOBA_WSPOLPRACUJACA:
        if wybrany is not None:
            raise Odmowa(
                "zus.wspolpracuje_z_zbedne",
                "Ta osoba nie jest osobą współpracującą.",
                "Zostaw to pole puste.",
                pole="wspolpracuje_z",
            )
        return None
    platnicy = _platnicy(k, od, do)
    if wybrany is None:
        # W JDG jest jeden płatnik, więc wpisuje się go sam. Przy wielu wspólnikach wybór jest obowiązkowy.
        if len(platnicy) == 1:
            return platnicy[0]
        raise Odmowa(
            "zus.brak_wspolnika_wspolpracujacej",
            "Nie wskazano, z którym wspólnikiem ta osoba współpracuje.",
            "Popraw okres tej osoby i wybierz wspólnika.",
            pole="wspolpracuje_z",
        )
    if wybrany not in platnicy:
        raise Odmowa(
            "zus.wspolpracuje_z_zla_osoba",
            "Można wskazać tylko właściciela albo wspólnika.",
            "Wybierz osobę z listy.",
            pole="wspolpracuje_z",
        )
    return wybrany


def _podstawa(zmiana: ZmianaPodstawy, kwota: Decimal | None, dotychczasowa: Decimal | None) -> Decimal | None:
    # Puste pole kwoty przy BEZ_ZMIAN niczego nie kasuje. NAJNIZSZA usuwa kwotę, KWOTA wymaga wartości.
    match zmiana:
        case ZmianaPodstawy.BEZ_ZMIAN:
            return dotychczasowa
        case ZmianaPodstawy.NAJNIZSZA:
            return None
        case ZmianaPodstawy.KWOTA:
            if kwota is None:
                raise Odmowa(
                    "zus.podstawa_brak_kwoty",
                    "Wybrano własną podstawę, ale nie podano kwoty.",
                    "Wpisz kwotę albo wybierz najniższą podstawę.",
                    pole="podstawa_deklarowana",
                )
            return kwota
        case _:
            assert_never(zmiana)


def _sprawdz_pierwszy_dzien(od: date) -> None:
    if od.day != 1:
        raise Odmowa(
            "zus.miesiac_od_pierwszego",
            "Zmiana działa od pierwszego dnia miesiąca.",
            "Podaj pierwszy dzień miesiąca.",
            pole="od",
        )


def _wymagany_okres(k: Kontekst, okres_id: int) -> OkresOsoby:
    okres = baza.wczytaj_okres(k.conn, okres_id)
    if okres is None:
        raise ValueError(f"Okres ubezpieczenia {okres_id} nie istnieje.")
    return okres


def _wymagany_okres_wspolnika(k: Kontekst, okres_id: int) -> OkresWspolnika:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_id)
    if okres is None:
        raise ValueError(f"Okres wspólnika {okres_id} nie istnieje.")
    return okres


def _skutek(k: Kontekst, osoba_id: int, od: date, do: date | None, stary: OkresOsoby | None) -> SkutekZmiany:
    # Korekta liczy miesiące z obu wersji okresu, a otwarty koniec to dzisiaj, bo płatności są tylko do tej chwili.
    dzis = k.zegar.dzis()
    start = od if stary is None else min(od, stary.od)
    konce = [dzis, start] + [koniec for koniec in (do, None if stary is None else stary.do) if koniec is not None]
    return skutek_zmiany(k, osoba_id, Okres(start, max(konce)))


def _dzien_okresu(k: Kontekst, do: date | None) -> date:
    # Okres otwarty albo kończący się w przyszłości sprawdza kod na koniec bieżącego miesiąca.
    dzis = k.zegar.dzis()
    if do is None or do > dzis:
        return Okres.miesiac(dzis.year, dzis.month).do
    return do


def _w_okresie(od: date, do: date | None, dzien: date) -> bool:
    return od <= dzien and (do is None or dzien <= do)


def _do_tekst(do: date | None) -> str:
    return "bez końca" if do is None else _dzien(do)


def _dzien(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _opis_okresu(
    od: date,
    do: date | None,
    kod: str,
    zakres: tuple[Skladka, ...],
    podstawa: Decimal | None,
) -> str:
    skladki = ", ".join(skladka.value for skladka in zakres) or "brak składek"
    tekst = f"od {_dzien(od)} do {_do_tekst(do)}, kod {kod}, składki: {skladki}"
    if podstawa is None:
        return f"{tekst}, podstawa najniższa"
    return f"{tekst}, podstawa {kwota_tekst(podstawa)} zł"


def _opis_okresu_wspolnika(okres: OkresWspolnika) -> str:
    return f"od {_dzien(okres.od)} do {_do_tekst(okres.do)}, rodzaj {okres.rodzaj.value}"


def _opis_chorobowej(k: Kontekst, okres: OkresWspolnika, od: date) -> str:
    stan = baza.ostatnia_zmiana_chorobowej(k.conn, okres.id, od)
    if stan is None:
        stan = okres.chorobowa
    return "brak danych" if stan is None else ("chorobowe" if stan else "bez chorobowego")


def _opis_tytulu(k: Kontekst, okres: OkresWspolnika, od: date) -> str:
    tytul = baza.ostatni_tytul(k.conn, okres.id, od)
    return "brak danych" if tytul is None else _opis_tytulu_wartosci(tytul)


def _opis_tytulu_wartosci(tytul: TytulSkladek) -> str:
    return "tytuł jdg" if tytul is TytulSkladek.JDG else "tytuł wspólnika"


def _grosze(kwota: Decimal | None) -> int | None:
    return None if kwota is None else na_grosze(kwota)


@contextmanager
def _odmowy_bazy() -> Iterator[None]:
    # Ograniczenia bazy zamienia się na odmowę z kodem, a nieznany błąd idzie dalej bez zmian.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


# Etat i zlecenia u innych płatników: wpisy, z których czytają kroki 3 i 6.
_OPERACJA_ETATU = "zus.etat_zapisz"
_TABELA_ETATU = "podstawa_etatu"
_RODZAJ_ZLECENIA = "zus.zlecenie_obce"
_RODZAJ_ZMIANY_PODSTAWY = "zus.zlecenie_zmiana_podstawy"
_KOD_WYBRANY = "wybrane"
_KOD_OBOWIAZKOWY = "obowiazkowe"
_POWOD_PONOWNEGO_ZAPISU = "Umowa zapisana ponownie z tym samym początkiem."
_POWOD_PONOWNEJ_ZMIANY = "Zmiana podstawy zapisana ponownie od tego samego miesiąca."


@dataclass(frozen=True, slots=True)
class _Etat:
    osoba_id: int
    od: date
    do: date | None
    kwota_gr: int
    stary: PodstawaEtatu | None
    podglad: SkutekZapisu


@dataclass(frozen=True, slots=True)
class _Zlecenie:
    kod: str
    okres: Okres
    wartosc: str
    stary: Oswiadczenie | None
    podglad: SkutekZapisu


@dataclass(frozen=True, slots=True)
class _Zmiana:
    kod: str
    okres: Okres
    wartosc: str
    stare: tuple[Oswiadczenie, ...]
    podglad: SkutekZapisu


def podglad_zapisz_podstawe_etatu(k: Kontekst, p: ZapiszPodstaweEtatu) -> SkutekZapisu:
    return _przygotuj_etat(k, p).podglad


def zapisz_podstawe_etatu(k: Kontekst, p: ZapiszPodstaweEtatu) -> WynikZapisu:
    przygotowany = _przygotuj_etat(k, p)
    potwierdzenie.sprawdz(k, przygotowany.podglad)
    teraz = k.zegar.teraz()
    with _odmowy_bazy(), transakcja(k.conn):
        if p.id is None:
            etat_id = baza.dodaj_etat(
                k.conn,
                osoba_id=przygotowany.osoba_id,
                od=przygotowany.od,
                do=przygotowany.do,
                kwota_gr=przygotowany.kwota_gr,
                teraz=teraz,
            )
        else:
            etat_id = p.id
            baza.popraw_etat(
                k.conn, etat_id, od=przygotowany.od, do=przygotowany.do, kwota_gr=przygotowany.kwota_gr
            )
        po = baza.wczytaj_etat(k.conn, etat_id)
        dziennik.zapisz(k, _OPERACJA_ETATU, _TABELA_ETATU, etat_id, przygotowany.stary, po)
    return WynikZapisu(etat_id, przygotowany.podglad.do_korekty, przygotowany.podglad.uwagi)


def _przygotuj_etat(k: Kontekst, p: ZapiszPodstaweEtatu) -> _Etat:
    _sprawdz_osobe(k, p.osoba_id)
    od = p.miesiac_od.od
    _sprawdz_pierwszy_dzien(od)
    do = None if p.miesiac_do is None else p.miesiac_do.do
    kwota_gr = na_grosze(p.kwota)
    stary = None if p.id is None else _wymagany_etat(k, p.id)
    if stary is not None and stary.osoba_id != p.osoba_id:
        raise ValueError(f"Podstawa etatu {stary.id} należy do innej osoby.")
    _sprawdz_nakladanie_etatu(k, p.osoba_id, p.id, od, do)
    skutek = _skutek_dat(k, p.osoba_id, od, do, None if stary is None else (stary.od, stary.do))
    podglad = SkutekZapisu(
        id=p.id,
        przed="brak etatu" if stary is None else _opis_etatu(stary.od, stary.do, stary.kwota),
        po=_opis_etatu(od, do, z_groszy(kwota_gr)),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )
    return _Etat(
        osoba_id=p.osoba_id, od=od, do=do, kwota_gr=kwota_gr, stary=stary, podglad=podglad
    )


def _wymagany_etat(k: Kontekst, etat_id: int) -> PodstawaEtatu:
    etat = baza.wczytaj_etat(k.conn, etat_id)
    if etat is None:
        raise ValueError(f"Podstawa etatu {etat_id} nie istnieje.")
    return etat


def _sprawdz_nakladanie_etatu(k: Kontekst, osoba_id: int, pomin_id: int | None, od: date, do: date | None) -> None:
    nachodzace = baza.nakladajace_etaty(k.conn, osoba_id, od, do, pomin_id)
    if nachodzace:
        inny = nachodzace[0]
        raise Odmowa(
            "zus.okres_nachodzi",
            f"Ten okres nachodzi na zapisany okres od {_dzien(inny.od)} do {_do_tekst(inny.do)}.",
            "Popraw daty albo wycofaj tamten wpis.",
            pole="od",
        )


def _skutek_dat(
    k: Kontekst, osoba_id: int, od: date, do: date | None, stary: tuple[date, date | None] | None
) -> SkutekZmiany:
    # Ta sama zasada co przy okresie: liczą się miesiące obu wersji, a otwarty koniec to dzisiaj.
    dzis = k.zegar.dzis()
    start = od if stary is None else min(od, stary[0])
    konce = [dzis, start] + [koniec for koniec in (do, None if stary is None else stary[1]) if koniec is not None]
    return skutek_zmiany(k, osoba_id, Okres(start, max(konce)))


def _opis_etatu(od: date, do: date | None, kwota: Decimal) -> str:
    return f"od {_dzien(od)} do {_do_tekst(do)}, {kwota_tekst(kwota)} zł"


def zlecenia_obce(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[ZlecenieObce, ...]:
    # Jedyny odczyt zleceń. Podstawa to ostatnia zmiana, która zaczyna się nie później niż koniec okresu.
    umowy = sorted(
        (wpis for wpis in oswiadczenia(k, _RODZAJ_ZLECENIA, okres) if wpis.osoba_id == osoba_id),
        key=lambda wpis: (wpis.od, wpis.id),
    )
    return tuple(
        ZlecenieObce(
            od=umowa.od,
            do=_koniec_umowy(umowa),
            podstawa=_podstawa_umowy(k, osoba_id, umowa, okres),
            wybrany_tytul=umowa.kod == _KOD_WYBRANY,
        )
        for umowa in umowy
    )


def _koniec_umowy(umowa: Oswiadczenie) -> date:
    # Zapis zawsze podaje koniec umowy zlecenia, więc brak końca to błąd programu, a nie odmowa.
    if umowa.do is None:
        raise ValueError(f"Umowa zlecenia {umowa.id} nie ma końca.")
    return umowa.do


def _podstawa_umowy(k: Kontekst, osoba_id: int, umowa: Oswiadczenie, okres: Okres) -> Decimal:
    zmiany = [
        zmiana
        for zmiana in oswiadczenia(k, _RODZAJ_ZMIANY_PODSTAWY, Okres(umowa.od, okres.do))
        if zmiana.osoba_id == osoba_id and zmiana.kod == umowa.od.isoformat()
    ]
    if not zmiany:
        return Decimal(umowa.wartosc)
    return Decimal(max(zmiany, key=lambda zmiana: (zmiana.od, zmiana.id)).wartosc)


def _wymagana_umowa(k: Kontekst, osoba_id: int, umowa_od: date) -> Oswiadczenie:
    for umowa in oswiadczenia(k, _RODZAJ_ZLECENIA, Okres(umowa_od, umowa_od)):
        if umowa.osoba_id == osoba_id and umowa.od == umowa_od:
            return umowa
    raise Odmowa(
        "zus.zlecenie_brak_umowy",
        "Nie ma umowy, która zaczyna się tego dnia.",
        "Najpierw zapisz umowę.",
        pole="umowa_od",
    )


def _opis_zlecenia(od: date, do: date, podstawa: Decimal, wybrany: bool) -> str:
    tytul = "wybrany tytuł" if wybrany else "bez wyboru tytułu"
    return f"od {_dzien(od)} do {_dzien(do)}, podstawa {kwota_tekst(podstawa)} zł, {tytul}"


def _wartosc_kwoty(kwota: Decimal) -> str:
    # Oświadczenie trzyma kwotę tekstem z groszami, np. 5652.00. Ułamek grosza odrzuca na_grosze.
    return f"{z_groszy(na_grosze(kwota)):.2f}"


def podglad_zapisz_zlecenie_obce(k: Kontekst, p: ZapiszZlecenieObce) -> SkutekZapisu:
    return _przygotuj_zlecenie(k, p).podglad


def zapisz_zlecenie_obce(k: Kontekst, p: ZapiszZlecenieObce) -> WynikZapisu:
    przygotowane = _przygotuj_zlecenie(k, p)
    potwierdzenie.sprawdz(k, przygotowane.podglad)
    with transakcja(k.conn):
        # Ponowny zapis umowy z tym samym początkiem zastępuje poprzedni wpis. Dziennik zapisuje go rdzeń.
        if przygotowane.stary is not None:
            cofnij_oswiadczenie(k, przygotowane.stary.id, _POWOD_PONOWNEGO_ZAPISU)
        oswiadczenie_id = zapisz_oswiadczenie(
            k,
            _RODZAJ_ZLECENIA,
            przygotowane.kod,
            przygotowane.okres,
            przygotowane.wartosc,
            k.zegar.dzis(),
            p.osoba_id,
        )
    return WynikZapisu(oswiadczenie_id, przygotowane.podglad.do_korekty, przygotowane.podglad.uwagi)


def _przygotuj_zlecenie(k: Kontekst, p: ZapiszZlecenieObce) -> _Zlecenie:
    _sprawdz_osobe(k, p.osoba_id)
    okres = Okres(p.od, p.do)
    stary = next(
        (wpis for wpis in oswiadczenia(k, _RODZAJ_ZLECENIA, okres) if wpis.osoba_id == p.osoba_id and wpis.od == p.od),
        None,
    )
    skutek = _skutek_dat(k, p.osoba_id, p.od, p.do, None if stary is None else (stary.od, stary.do))
    podglad = SkutekZapisu(
        id=None if stary is None else stary.id,
        przed=(
            "brak umowy"
            if stary is None
            else _opis_zlecenia(
                stary.od,
                _koniec_umowy(stary),
                _podstawa_umowy(k, p.osoba_id, stary, okres),
                stary.kod == _KOD_WYBRANY,
            )
        ),
        po=_opis_zlecenia(p.od, p.do, p.podstawa, p.wybrany_tytul),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )
    return _Zlecenie(
        kod=_KOD_WYBRANY if p.wybrany_tytul else _KOD_OBOWIAZKOWY,
        okres=okres,
        wartosc=_wartosc_kwoty(p.podstawa),
        stary=stary,
        podglad=podglad,
    )


def podglad_zmien_podstawe_zlecenia(k: Kontekst, p: ZmienPodstaweZlecenia) -> SkutekZapisu:
    return _przygotuj_zmiane(k, p).podglad


def zmien_podstawe_zlecenia(k: Kontekst, p: ZmienPodstaweZlecenia) -> WynikZapisu:
    przygotowana = _przygotuj_zmiane(k, p)
    potwierdzenie.sprawdz(k, przygotowana.podglad)
    with transakcja(k.conn):
        for stara in przygotowana.stare:
            cofnij_oswiadczenie(k, stara.id, _POWOD_PONOWNEJ_ZMIANY)
        zmiana_id = zapisz_oswiadczenie(
            k,
            _RODZAJ_ZMIANY_PODSTAWY,
            przygotowana.kod,
            przygotowana.okres,
            przygotowana.wartosc,
            k.zegar.dzis(),
            p.osoba_id,
        )
    return WynikZapisu(zmiana_id, przygotowana.podglad.do_korekty, przygotowana.podglad.uwagi)


def _przygotuj_zmiane(k: Kontekst, p: ZmienPodstaweZlecenia) -> _Zmiana:
    _sprawdz_osobe(k, p.osoba_id)
    umowa = _wymagana_umowa(k, p.osoba_id, p.umowa_od)
    koniec = _koniec_umowy(umowa)
    if not umowa.od <= p.od_miesiaca.od <= koniec:
        raise Odmowa(
            "zus.zlecenie_zmiana_poza_umowa",
            "Zmiana podstawy ma być w czasie umowy.",
            "Wybierz miesiąc, w którym umowa trwa.",
            pole="od_miesiaca",
        )
    okres = Okres(p.od_miesiaca.od, koniec)
    kod = p.umowa_od.isoformat()
    stare = tuple(
        wpis
        for wpis in oswiadczenia(k, _RODZAJ_ZMIANY_PODSTAWY, okres)
        if wpis.osoba_id == p.osoba_id and wpis.kod == kod and wpis.od == okres.od
    )
    skutek = _skutek_dat(k, p.osoba_id, okres.od, okres.do, None)
    podglad = SkutekZapisu(
        id=None if not stare else stare[0].id,
        przed=f"podstawa {kwota_tekst(_podstawa_umowy(k, p.osoba_id, umowa, p.od_miesiaca))} zł",
        po=f"podstawa {kwota_tekst(p.podstawa)} zł od {_dzien(okres.od)}",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )
    return _Zmiana(kod=kod, okres=okres, wartosc=_wartosc_kwoty(p.podstawa), stare=stare, podglad=podglad)
