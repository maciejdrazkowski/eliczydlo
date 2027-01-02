"""Usługa podatku od przychodów z budynków: liczenie miesiąca i roku, wpłaty, zobowiązania i zapis budynków.

Zapis budynków i przychodów podmiotów powiązanych idzie w jednej transakcji. Powierzchnia i kwota przechodzą kontrolę
przed zapisem, więc zła wartość nie trafia do bazy. Wpłaty czyta rdzeń, a raty decyzji ordynacja.
"""

from __future__ import annotations

import calendar
from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_budynki as baza
from eliczydlo.moduly.cit.baza_budynki import ZapisBudynku
from eliczydlo.moduly.cit.dane import Temat
from eliczydlo.moduly.cit.dane_budynki import (
    Budynek,
    BudynkiRoku,
    DaneBudynki,
    ListaBudynkow,
    OdpowiedziBudynki,
    OdpowiedzNaBudynki,
    PokazBudynki,
    PrzychodyBudynkow,
    ZapisaneBudynki,
    ZapisanaOdpowiedz,
    ZapiszBudynki,
)
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_budynki import WYBOR_BUDYNKI, sprawdz_powierzchnie
from eliczydlo.moduly.cit.usluga_rok import data_zlozenia_zeznania, rok_podatkowy, sprawdz_podatnika
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.usluga import objete_decyzja
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty, RodzajZapisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = ("cit.brak_odpowiedzi",)

TEMAT_ODPOWIEDZI: Temat[OdpowiedziBudynki] = Temat(kod="budynki", typ=OdpowiedziBudynki, kwoty=())
TEMAT_PRZYCHODY: Temat[PrzychodyBudynkow] = Temat(kod="budynki", typ=PrzychodyBudynkow, kwoty=("przychody_powiazanych",))

_KLUCZ_TERMIN = "cit.budynki_termin"
_KLUCZ_ZOBOWIAZANIA = "cit.budynki"
_POWOD_NOWEGO_ZAPISU = "Nowy zapis budynków miesiąca."


def budynki_miesiaca(k: Kontekst, miesiac: int, rok: int) -> Obliczenie:
    """Podatek z budynków za miesiąc. Bez budynków wynik to zera, a bez odpowiedzi o roku to odmowa."""
    okres = _miesiac(rok, miesiac)
    rok_okres = _rok(k, okres.do)
    return policz(
        WYBOR_BUDYNKI,
        _dane_miesiaca(k, okres, rok_okres),
        cechy=k.firma.na_dzien(okres.do),
        na_dzien=rok_okres.do,
        przepisy=k.przepisy,
    )


def budynki_roku(k: Kontekst, rok: Okres) -> BudynkiRoku:
    """Należny podatek z budynków za miesiące roku i wpłaty zrobione w roku, art. 24b ust. 14."""
    nalezne = Decimal(0)
    for miesiac in rok.miesiace():
        nalezne += budynki_miesiaca(k, miesiac.od.month, miesiac.od.year).kwota("podatek").wartosc
    return BudynkiRoku(nalezne=nalezne, zaplacone=budynki_zaplacone(k, rok, rok.do))


def budynki_zaplacone(k: Kontekst, okres: Okres, do_dnia: date) -> Decimal:
    """Wpłaty podatku z budynków za miesiące okresu, z datą nie późniejszą niż `do_dnia`.

    Storno i wpłata przez nie cofnięta się nie liczą, tak jak w zobowiązaniach ordynacji.
    """
    miesiace = {(miesiac.od.year, miesiac.od.month) for miesiac in okres.miesiace()}
    razem = Decimal(0)
    for rok in range(okres.od.year, okres.do.year + 1):
        wiersze = rdzen_zapisy.wplaty(k, RodzajWplaty.CIT_BUDYNKI, rok)
        stornujace = {wiersz.koryguje_id for wiersz in wiersze if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO}
        for wiersz in wiersze:
            if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO or wiersz.id in stornujace:
                continue
            if wiersz.data <= do_dnia and _para(wiersz.okres) in miesiace:
                razem += wiersz.kwota
    return razem


def zobowiazania_budynki(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Zobowiązania za każdy miesiąc roku, gdy spółka ma budynki. Bez odpowiedzi o budynki zostaje pozycja bez kwoty."""
    if not _podatnik(k, okres.do):
        return ()
    try:
        sa_budynki = odpowiedzi(k, TEMAT_ODPOWIEDZI, okres).sa_budynki
    except Odmowa as blad:
        return tuple(_pozycja_bez_kwoty(k, okres, miesiac, blad) for miesiac in okres.miesiace())
    if not sa_budynki:
        return ()
    return tuple(_zobowiazanie(k, okres, miesiac) for miesiac in okres.miesiace())


def zapisz_budynki(k: Kontekst, p: ZapiszBudynki) -> ZapisaneBudynki:
    """Zastępuje budynki miesiąca i przychody powiązanych. Poprzednie wiersze zostają w dzienniku jako cofnięte."""
    _rok(k, p.miesiac.do)
    zapisy = tuple(_zapis(numer, b) for numer, b in enumerate(p.budynki))
    with transakcja(k.conn):
        for wiersz_id, _ in baza.czynne(k.conn, p.miesiac.od):
            baza.cofnij(k.conn, wiersz_id, _POWOD_NOWEGO_ZAPISU, k.zegar.teraz())
        for zapis in zapisy:
            baza.dodaj(k.conn, p.miesiac, zapis, k.zegar.teraz())
        zapisz_odpowiedzi(k, TEMAT_PRZYCHODY, p.miesiac, PrzychodyBudynkow(p.przychody_powiazanych))
    return ZapisaneBudynki(miesiac=p.miesiac, liczba=len(zapisy))


def odpowiedz_na_budynki(k: Kontekst, p: OdpowiedzNaBudynki) -> ZapisanaOdpowiedz:
    okres = rok_podatkowy(k, p.rok)
    zapisz_odpowiedzi(k, TEMAT_ODPOWIEDZI, okres, OdpowiedziBudynki(sa_budynki=p.sa_budynki))
    return ZapisanaOdpowiedz(rok=okres, sa_budynki=p.sa_budynki)


def pokaz_budynki(k: Kontekst, p: PokazBudynki) -> ListaBudynkow:
    _rok(k, p.miesiac.do)
    return ListaBudynkow(wiersze=tuple(budynek for _, budynek in baza.czynne(k.conn, p.miesiac.od)))


def _rok(k: Kontekst, dzien: date) -> Okres:
    rok = rok_podatkowy(k, dzien)
    sprawdz_podatnika(k, rok)
    return rok


def _miesiac(rok: int, miesiac: int) -> Okres:
    return Okres(date(rok, miesiac, 1), date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]))


def _para(okres_tekst: str) -> tuple[int, int]:
    rok, miesiac = okres_tekst.split("-")
    return int(rok), int(miesiac)


def _podatnik(k: Kontekst, dzien: date) -> bool:
    # Rok sprzed początku przepisów zostaje w starym programie, więc nie ma dla niego pozycji.
    if dzien < OD_ROKU_PODATKOWEGO:
        return False
    try:
        cechy = k.firma.na_dzien(dzien)
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma podatku z budynków.
        if blad.kod != "firma.brak_cech":
            raise
        return False
    return WYBOR_BUDYNKI.dostepnosc(cechy, dzien).stan is Stan.LICZY


def _dane_miesiaca(k: Kontekst, okres: Okres, rok_okres: Okres) -> DaneBudynki:
    if not odpowiedzi(k, TEMAT_ODPOWIEDZI, rok_okres).sa_budynki:
        return DaneBudynki(koniec_miesiaca=okres.do, budynki=(), przychody_powiazanych=Decimal(0))
    budynki = tuple(budynek for _, budynek in baza.czynne(k.conn, okres.od))
    if not budynki:
        raise Odmowa(
            kod="cit.brak_odpowiedzi",
            komunikat="W roku są budynki, a za ten miesiąc nie ma żadnego budynku.",
            co_dalej="Wpisz budynki za ten miesiąc albo zmień odpowiedź o budynki w roku.",
            pole="budynki",
        )
    przychody = odpowiedzi(k, TEMAT_PRZYCHODY, okres).przychody_powiazanych
    return DaneBudynki(
        koniec_miesiaca=okres.do,
        budynki=budynki,
        przychody_powiazanych=Decimal(0) if przychody is None else przychody,
    )


def _termin(k: Kontekst, rok_okres: Okres, koniec: date) -> Termin:
    termin = k.przepisy.termin(_KLUCZ_TERMIN, koniec, wersja_na=rok_okres.do)
    # Zeznanie złożone przed terminem za ostatni miesiąc roku skraca ten termin do dnia złożenia, ust. 11 zdanie drugie.
    if koniec == rok_okres.do:
        zlozenie = data_zlozenia_zeznania(k, rok_okres)
        if zlozenie is not None and zlozenie < termin.dzien:
            return replace(termin, dzien=zlozenie)
    return termin


def _zobowiazanie(k: Kontekst, rok_okres: Okres, miesiac: Okres) -> Zobowiazanie:
    encja_id = f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
    termin = _termin(k, rok_okres, miesiac.do)
    try:
        kwota = budynki_miesiaca(k, miesiac.od.month, miesiac.od.year).kwota("podatek").wartosc
    except Odmowa as blad:
        return _pozycja(encja_id, termin, None, None, blad)
    return _pozycja(encja_id, termin, kwota, _zostalo(k, miesiac, kwota), None)


def _pozycja_bez_kwoty(k: Kontekst, rok_okres: Okres, miesiac: Okres, blad: Odmowa) -> Zobowiazanie:
    encja_id = f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
    return _pozycja(encja_id, _termin(k, rok_okres, miesiac.do), None, None, blad)


def _pozycja(
    encja_id: str, termin: Termin, kwota: Decimal | None, zostalo: Decimal | None, blad: Odmowa | None,
) -> Zobowiazanie:
    return Zobowiazanie(
        klucz=_KLUCZ_ZOBOWIAZANIA,
        nazwa=f"Podatek od budynków za {encja_id}",
        kwota=kwota,
        termin=termin,
        encja="budynki_cit",
        encja_id=encja_id,
        zostalo=zostalo,
        powod_braku_kwoty=None if blad is None else blad.opis(),
    )


def _zostalo(k: Kontekst, miesiac: Okres, kwota: Decimal) -> Decimal | None:
    try:
        objete = objete_decyzja(k, Zobowiazanie67a.CIT_BUDYNKI, miesiac)
    except Odmowa:
        # Nie wiadomo, jaka część podatku jest w decyzji, więc nie wiadomo, co zostało.
        return None
    # Raty decyzji liczą całą należność podatku, także zapłaconą ratami, więc zapłaconego ratami nie odejmuje się drugi raz.
    # Pozostałą część rat pokazują zobowiązania rat z ordynacji.
    return max(Decimal(0), kwota - budynki_zaplacone(k, miesiac, date.max) - objete)


def _zapis(numer: int, b: Budynek) -> ZapisBudynku:
    sprawdz_powierzchnie(b, numer)
    if b.wartosc_poczatkowa < 0:
        raise ValueError(f"Wartość początkowa budynku {numer} jest ujemna. To błąd danych.")
    return ZapisBudynku(
        nazwa=b.nazwa,
        wartosc_gr=na_grosze(b.wartosc_poczatkowa),
        powierzchnia_setne=_setne(b.powierzchnia, f"budynki.{numer}.powierzchnia"),
        oddana_setne=_setne(b.powierzchnia_oddana, f"budynki.{numer}.powierzchnia_oddana"),
        spoleczna_setne=_setne(b.powierzchnia_spoleczna, f"budynki.{numer}.powierzchnia_spoleczna"),
        zwolniony=b.zwolniony_program,
    )


def _setne(powierzchnia: Decimal, pole: str) -> int:
    setne = powierzchnia.scaleb(2)
    if setne != setne.to_integral_value():
        raise Odmowa(
            kod="cit.powierzchnia_bledna",
            komunikat="Powierzchnia ma najwyżej dwa miejsca po przecinku.",
            co_dalej="Popraw powierzchnię budynku.",
            pole=pole,
        )
    return int(setne)
