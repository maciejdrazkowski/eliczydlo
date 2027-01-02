"""Usługa inwestycji zwolnionych z PIT: zapis decyzji, kwot i pomocy oraz zwolnienie za okres ze śladem."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_inwestycje import (
    DaneZwolnieniaInwestycji,
    DochodZwolniony,
    KwotyMiesiaca,
    ListaInwestycji,
    ListaZwolnienia,
    MiesiacInwestycji,
    PodstawaZwolnienia,
    RodzajPomocy,
    WierszInwestycji,
    WierszZwolnienia,
)
from eliczydlo.moduly.pit.reguly_inwestycje import ZWOLNIENIE_PSI, ZWOLNIENIE_SSE
from eliczydlo.moduly.pit.usluga_zeznanie_termin import dzien_cech
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "inwestycja_zwolniona"
_TABELA_KWOTY = "inwestycja_kwota"
_TABELA_POMOCY = "inwestycja_pomoc"
# Kod ujemnej kwoty jest wspólny z ulgami, więc zapis inwestycji nie ma osobnego kodu.
_KOD_KWOTY_UJEMNEJ = "pit.ulga_kwota_ujemna"

KODY_ODMOW: tuple[str, ...] = (
    "pit.zwolnienie_czesc_miesiaca",
    "pit.inwestycja_zle_daty",
    "pit.inwestycja_brak",
    "pit.inwestycja_brak_wpisu",
    "pit.miesiac_zly",
)


@dataclass(frozen=True, slots=True)
class ZapisPomocy:
    """Pomoc pozostała na 1 stycznia w zapisie dziennika: rok i kwota."""

    rok: int
    pozostalo: Decimal


@dataclass(frozen=True, slots=True)
class ZwolnienieInwestycji:
    inwestycja_id: int
    podstawa: PodstawaZwolnienia
    obliczenie: Obliczenie


def zwolnienie_roku_inwestycji(
    k: Kontekst, okres: Okres, wspolnik_id: str | None
) -> tuple[ZwolnienieInwestycji, ...]:
    """Zwolnienie za okres dla każdej czynnej inwestycji, z pełnym śladem. SSE pomija, gdy nie obowiązuje w roku."""
    _sprawdz_okres(okres)
    inwestycje = baza.czynne_inwestycje(k.conn)
    if not inwestycje:
        return ()
    rok = okres.od.year
    na_dzien = date(rok, 12, 31)
    cechy = _cechy(k, wspolnik_id, rok)
    udzial = _udzial_na(k, wspolnik_id, rok)
    sse_obowiazuje = k.przepisy.obowiazuje("pit.sse_okres", na_dzien).obowiazuje
    wynik: list[ZwolnienieInwestycji] = []
    for inwestycja in inwestycje:
        if inwestycja.podstawa is PodstawaZwolnienia.SSE and not sse_obowiazuje:
            continue
        wybor = ZWOLNIENIE_SSE if inwestycja.podstawa is PodstawaZwolnienia.SSE else ZWOLNIENIE_PSI
        dane = _dane(k, inwestycja, okres, udzial)
        obliczenie = policz(wybor, dane, cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy)
        wynik.append(ZwolnienieInwestycji(inwestycja.id, inwestycja.podstawa, obliczenie))
    return tuple(wynik)


def dochod_zwolniony_inwestycje(
    k: Kontekst, okres: Okres, wspolnik_id: str | None
) -> tuple[DochodZwolniony, ...]:
    """Dochód zwolniony do odjęcia od przychodu i kosztów. Jedna pozycja na inwestycję, także z zerami."""
    return tuple(
        DochodZwolniony(
            podstawa=zwolnienie.podstawa,
            przychod=zwolnienie.obliczenie.kwota("przychod").wartosc,
            koszty=zwolnienie.obliczenie.kwota("koszty").wartosc,
            dochod=zwolnienie.obliczenie.kwota("dochod_zwolniony").wartosc,
        )
        for zwolnienie in zwolnienie_roku_inwestycji(k, okres, wspolnik_id)
    )


def dodaj_inwestycje(
    k: Kontekst,
    *,
    podstawa: PodstawaZwolnienia,
    numer: str,
    dzien_wszczecia: date,
    dzien_wydania: date,
    dzien_konca: date,
    rodzaj_pomocy: RodzajPomocy,
    dzien_startu_pomocy: date | None,
    max_pomoc: Decimal,
) -> int:
    _sprawdz_daty(dzien_wszczecia, dzien_wydania, dzien_konca)
    _sprawdz_kwote(max_pomoc, "max_pomoc")
    if (
        podstawa is PodstawaZwolnienia.PSI
        and dzien_startu_pomocy is None
        and k.przepisy.obowiazuje("pit.psi_nowe_zasady", dzien_wszczecia).obowiazuje
        and k.przepisy.obowiazuje("pit.psi_nowe_zasady", dzien_wydania).obowiazuje
    ):
        raise _brak_startu()
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        inwestycja_id = baza.dodaj_inwestycje(
            k.conn,
            podstawa=podstawa,
            numer=numer,
            dzien_wszczecia=dzien_wszczecia,
            dzien_wydania=dzien_wydania,
            dzien_konca=dzien_konca,
            rodzaj_pomocy=rodzaj_pomocy,
            dzien_startu_pomocy=dzien_startu_pomocy,
            max_pomoc=max_pomoc,
            teraz=teraz,
        )
        po = _wczytaj(k, inwestycja_id)
        dziennik.zapisz(k, "pit.inwestycja_dodaj", _TABELA, inwestycja_id, None, po)
    return inwestycja_id


def zmien_inwestycje(
    k: Kontekst,
    inwestycja_id: int,
    *,
    numer: str,
    dzien_wszczecia: date,
    dzien_wydania: date,
    dzien_konca: date,
    dzien_startu_pomocy: date | None,
    max_pomoc: Decimal,
) -> None:
    przed = _wymagaj_czynnej(k, inwestycja_id)
    _sprawdz_daty(dzien_wszczecia, dzien_wydania, dzien_konca)
    _sprawdz_kwote(max_pomoc, "max_pomoc")
    with transakcja(k.conn):
        baza.zmien_inwestycje(
            k.conn,
            inwestycja_id,
            numer=numer,
            dzien_wszczecia=dzien_wszczecia,
            dzien_wydania=dzien_wydania,
            dzien_konca=dzien_konca,
            dzien_startu_pomocy=dzien_startu_pomocy,
            max_pomoc=max_pomoc,
        )
        dziennik.zapisz(k, "pit.inwestycja_zmien", _TABELA, inwestycja_id, przed, _wczytaj(k, inwestycja_id))


def wycofaj_inwestycje(k: Kontekst, inwestycja_id: int) -> None:
    przed = _wymagaj_czynnej(k, inwestycja_id)
    with transakcja(k.conn):
        baza.wycofaj_inwestycje(k.conn, inwestycja_id, k.zegar.teraz())
        dziennik.zapisz(k, "pit.inwestycja_wycofaj", _TABELA, inwestycja_id, przed, None)


def zapisz_kwoty_inwestycji(k: Kontekst, inwestycja_id: int, miesiac: str, dane: KwotyMiesiaca) -> int:
    _wymagaj_czynnej(k, inwestycja_id)
    _sprawdz_miesiac(miesiac)
    _sprawdz_kwote(dane.przychod, "przychod")
    _sprawdz_kwote(dane.koszty, "koszty")
    _sprawdz_kwote(dane.podatek_zwolniony, "podatek_zwolniony")
    with transakcja(k.conn):
        try:
            kwota_id = baza.dodaj_kwote(k.conn, inwestycja_id, miesiac, dane, k.zegar.teraz())
        except sqlite3.IntegrityError as blad:
            # Wyzwalacz czynnego wpisu za ten miesiąc zwraca odmowę, a inny błąd bazy zostaje błędem.
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(k, "pit.inwestycja_kwota_zapisz", _TABELA_KWOTY, kwota_id, None, dane)
    return kwota_id


def cofnij_kwoty_inwestycji(k: Kontekst, kwota_id: int, powod: str) -> int:
    _wymagaj_kwoty_czynnej(k, kwota_id)
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_kwote(k.conn, kwota_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, "pit.inwestycja_kwota_cofnij", _TABELA_KWOTY, cofniecie_id, None, None, powod=powod)
    return cofniecie_id


def zapisz_pomoc(k: Kontekst, inwestycja_id: int, rok: int, pozostalo: Decimal) -> int:
    _wymagaj_czynnej(k, inwestycja_id)
    _sprawdz_kwote(pozostalo, "pomoc_na_poczatek_roku")
    with transakcja(k.conn):
        try:
            pomoc_id = baza.dodaj_pomoc(k.conn, inwestycja_id, rok, pozostalo, k.zegar.teraz())
        except sqlite3.IntegrityError as blad:
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(k, "pit.inwestycja_pomoc_zapisz", _TABELA_POMOCY, pomoc_id, None, ZapisPomocy(rok, pozostalo))
    return pomoc_id


def cofnij_pomoc(k: Kontekst, pomoc_id: int, powod: str) -> int:
    if not baza.pomoc_czynna_id(k.conn, pomoc_id):
        raise _brak_wpisu()
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_pomoc(k.conn, pomoc_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, "pit.inwestycja_pomoc_cofnij", _TABELA_POMOCY, cofniecie_id, None, None, powod=powod)
    return cofniecie_id


def lista_inwestycji(k: Kontekst, rok: int) -> ListaInwestycji:
    """Czynne inwestycje z kwotami firmy i pomocą za rok. Sumy biorą tylko miesiące tego roku."""
    wiersze: list[WierszInwestycji] = []
    for inwestycja in baza.czynne_inwestycje(k.conn):
        kwoty = [
            wiersz.dane
            for wiersz in baza.kwoty_czynne(k.conn, inwestycja.id)
            if wiersz.miesiac.startswith(f"{rok:04d}-")
        ]
        wiersze.append(
            WierszInwestycji(
                id=inwestycja.id,
                podstawa=inwestycja.podstawa,
                numer=inwestycja.numer,
                dzien_wszczecia=inwestycja.dzien_wszczecia,
                dzien_wydania=inwestycja.dzien_wydania,
                dzien_konca=inwestycja.dzien_konca,
                miesiace=len(kwoty),
                przychod=sum((kwota.przychod for kwota in kwoty), Decimal(0)),
                koszty=sum((kwota.koszty for kwota in kwoty), Decimal(0)),
                podatek_zwolniony=sum((kwota.podatek_zwolniony for kwota in kwoty), Decimal(0)),
                pomoc=baza.pomoc_czynna(k.conn, inwestycja.id, rok),
            )
        )
    return ListaInwestycji(wiersze=tuple(wiersze))


def pokaz_zwolnienie(k: Kontekst, rok: int, wspolnik_id: str | None) -> ListaZwolnienia:
    """Zwolnienie za rok dla każdej czynnej inwestycji. Miesiące to te, które weszły do zwolnienia."""
    zwolnienia = zwolnienie_roku_inwestycji(k, Okres.rok(rok), wspolnik_id)
    return ListaZwolnienia(wiersze=tuple(_wiersz_zwolnienia(zwolnienie) for zwolnienie in zwolnienia))


def _wiersz_zwolnienia(zwolnienie: ZwolnienieInwestycji) -> WierszZwolnienia:
    obliczenie = zwolnienie.obliczenie
    miesiace = tuple(
        kwota.klucz.removeprefix("przychod_udzialu.")
        for kwota in obliczenie.kwoty
        if kwota.klucz.startswith("przychod_udzialu.")
    )
    return WierszZwolnienia(
        inwestycja_id=zwolnienie.inwestycja_id,
        podstawa=zwolnienie.podstawa,
        miesiace=", ".join(miesiace) if miesiace else "brak",
        przychod=obliczenie.kwota("przychod").wartosc,
        koszty=obliczenie.kwota("koszty").wartosc,
        dochod=obliczenie.kwota("dochod_zwolniony").wartosc,
    )


def _dane(
    k: Kontekst, inwestycja: baza.Inwestycja, okres: Okres, udzial: Callable[[date], tuple[int, int]]
) -> DaneZwolnieniaInwestycji:
    rok = okres.od.year
    kwoty = {wiersz.miesiac: wiersz.dane for wiersz in baza.kwoty_czynne(k.conn, inwestycja.id)}
    miesiace: list[MiesiacInwestycji] = []
    # Pomoc liczy się od 1 stycznia, więc miesiące przed okresem też wchodzą do limitu.
    for miesiac in Okres(date(rok, 1, 1), okres.do).miesiace():
        licznik, mianownik = udzial(miesiac.do)
        klucz = f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
        miesiace.append(
            MiesiacInwestycji(
                poczatek=miesiac.od,
                koniec=miesiac.do,
                w_okresie=miesiac.od >= okres.od,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                kwoty=kwoty.get(klucz),
            )
        )
    return DaneZwolnieniaInwestycji(
        dzien_wszczecia=inwestycja.dzien_wszczecia,
        dzien_wydania=inwestycja.dzien_wydania,
        dzien_konca=inwestycja.dzien_konca,
        dzien_startu_pomocy=inwestycja.dzien_startu_pomocy,
        rodzaj_pomocy=inwestycja.rodzaj_pomocy,
        dzien_utraty=baza.dzien_utraty(k.conn, inwestycja.id),
        miesiace=tuple(miesiace),
        pomoc_na_poczatek_roku=baza.pomoc_czynna(k.conn, inwestycja.id, rok),
    )


def _udzial_na(k: Kontekst, wspolnik_id: str | None, rok: int) -> Callable[[date], tuple[int, int]]:
    # Udział bierze się z okna wspólnika na ostatni dzień miesiąca. Poza oknami udział to zero.
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        # Jednoosobowa firma ma cały przychód.
        def cala_firma(_: date) -> tuple[int, int]:
            return 1, 1

        return cala_firma
    okna = usluga_osoby.okna_osoby(k, osoba_id, rok)

    def udzial(koniec: date) -> tuple[int, int]:
        # Okno na koniec miesiąca ma pierwszeństwo. Gdy wspólnik odszedł w połowie miesiąca, miesiąc liczy się według okna, które obejmuje jego początek.
        for okno in okna:
            if okno.od <= koniec and (okno.do is None or koniec <= okno.do):
                return okno.licznik, okno.mianownik
        poczatek_miesiaca = koniec.replace(day=1)
        for okno in okna:
            if okno.od <= koniec and okno.do is not None and okno.do >= poczatek_miesiaca:
                return okno.licznik, okno.mianownik
        return 0, 1

    return udzial


def _cechy(k: Kontekst, wspolnik_id: str | None, rok: int) -> Cechy:
    # Wspólnik, który odszedł w roku, nie ma cech na koniec roku, więc cechy bierze się z dnia jego członkostwa.
    if wspolnik_id is None:
        return k.firma.na_dzien(date(rok, 12, 31))
    return k.firma.cechy_wspolnika(wspolnik_id, dzien_cech(k, wspolnik_id, rok))


def _sprawdz_okres(okres: Okres) -> None:
    pelne = okres.od.day == 1 and (okres.do + timedelta(days=1)).day == 1
    if not pelne or okres.od.year != okres.do.year:
        raise Odmowa(
            "pit.zwolnienie_czesc_miesiaca",
            "Zwolnienie liczy się za pełne miesiące jednego roku.",
            "Podaj okres od pierwszego do ostatniego dnia miesiąca.",
            pole="okres",
        )


def _sprawdz_daty(wszczecie: date, wydanie: date, koniec: date) -> None:
    if not wszczecie <= wydanie <= koniec:
        raise Odmowa(
            "pit.inwestycja_zle_daty",
            "Daty decyzji są w złej kolejności.",
            "Wszczęcie, wydanie i koniec muszą iść po sobie.",
            pole="dzien_wydania",
        )


def _sprawdz_kwote(kwota: Decimal, pole: str) -> None:
    if kwota < 0:
        raise Odmowa(_KOD_KWOTY_UJEMNEJ, "Kwota nie może być ujemna.", "Wpisz kwotę bez znaku minus.", pole=pole)


def _sprawdz_miesiac(miesiac: str) -> None:
    try:
        date.fromisoformat(f"{miesiac}-01")
    except ValueError:
        raise Odmowa(
            "pit.miesiac_zly",
            "Miesiąc ma być w postaci RRRR-MM.",
            "Wpisz miesiąc, np. 2026-03.",
            pole="miesiac",
        ) from None


def _wczytaj(k: Kontekst, inwestycja_id: int) -> baza.Inwestycja:
    inwestycja = baza.wczytaj_inwestycje(k.conn, inwestycja_id)
    if inwestycja is None:
        raise ValueError(f"Inwestycja {inwestycja_id} zapisana w tej transakcji nie jest odczytywalna.")
    return inwestycja


def _wymagaj_czynnej(k: Kontekst, inwestycja_id: int) -> baza.Inwestycja:
    for inwestycja in baza.czynne_inwestycje(k.conn):
        if inwestycja.id == inwestycja_id:
            return inwestycja
    raise Odmowa(
        "pit.inwestycja_brak",
        "Nie ma takiej czynnej inwestycji.",
        "Wybierz inwestycję z listy albo dodaj ją ponownie.",
        pole="inwestycja_id",
    )


def _wymagaj_kwoty_czynnej(k: Kontekst, kwota_id: int) -> None:
    if not baza.kwota_czynna(k.conn, kwota_id):
        raise _brak_wpisu()


def _brak_wpisu() -> Odmowa:
    return Odmowa(
        "pit.inwestycja_brak_wpisu",
        "Tego wpisu nie ma albo już go cofnięto.",
        "Wybierz wpis z listy.",
    )


def _brak_startu() -> Odmowa:
    return Odmowa(
        "pit.psi_brak_startu",
        "Podaj dzień, od którego działa pomoc.",
        "Znajdziesz go w decyzji o wsparciu.",
        pole="dzien_startu_pomocy",
    )
