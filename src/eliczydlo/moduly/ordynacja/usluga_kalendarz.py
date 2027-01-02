"""Usługa kalendarza ICS: bierze terminy z listy i składa z nich plik. Niczego nie liczy i nie zapisuje."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ordynacja.dane_terminy import NieSprawdzono, PokazTerminy, StanTerminu, TerminNaLiscie
from eliczydlo.moduly.ordynacja.kalendarz_ics import Wydarzenie, zbuduj
from eliczydlo.moduly.ordynacja.usluga_terminy import NAZWY_DZIALOW, terminy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.kalendarz_okres",
    "ordynacja.kalendarz_za_dlugi",
    "ordynacja.kalendarz_niepelny",
)


@dataclass(frozen=True, slots=True)
class PobierzKalendarz:
    od: date
    do: date
    mimo_brakow: bool


def kalendarz(k: Kontekst, p: PobierzKalendarz) -> Plik:
    _sprawdz_okres(p)
    wynik = terminy(k, PokazTerminy(okres=Okres(p.od, p.do), zalegle=False))
    if wynik.niesprawdzone and not p.mimo_brakow:
        raise _niepelny(wynik.niesprawdzone)
    tresc = zbuduj(_wydarzenia(wynik.wiersze), wytworzono=k.zegar.teraz())
    return Plik(
        nazwa=f"terminy-{p.od.isoformat()}_{p.do.isoformat()}.ics",
        typ_mime="text/calendar",
        tresc=tresc,
    )


def _sprawdz_okres(p: PobierzKalendarz) -> None:
    if p.do < p.od:
        raise Odmowa(
            kod="ordynacja.kalendarz_okres",
            komunikat="Koniec okresu jest przed początkiem.",
            co_dalej="Popraw daty.",
            pole="do",
        )
    if p.do > _najdalszy_koniec(p.od):
        raise Odmowa(
            kod="ordynacja.kalendarz_za_dlugi",
            komunikat="Kalendarz obejmuje najwyżej rok.",
            co_dalej="Wybierz krótszy okres.",
            pole="do",
        )


def _najdalszy_koniec(od: date) -> date:
    try:
        return od.replace(year=od.year + 1)
    except ValueError:
        # Luty kończy się dzień wcześniej, bo w roku następnym 29 lutego nie ma.
        return date(od.year + 1, 2, 28)


def _niepelny(niesprawdzone: tuple[NieSprawdzono, ...]) -> Odmowa:
    nazwy = dict(NAZWY_DZIALOW)
    dzialy = ", ".join(dict.fromkeys(nazwy[brak.modul] for brak in niesprawdzone))
    return Odmowa(
        kod="ordynacja.kalendarz_niepelny",
        komunikat=f"Nie sprawdzono terminów: {dzialy}.",
        co_dalej="Uzupełnij dane albo pobierz niepełny kalendarz.",
        pole="mimo_brakow",
    )


def _wydarzenia(wiersze: tuple[TerminNaLiscie, ...]) -> tuple[Wydarzenie, ...]:
    # Ten sam obowiązek może wrócić dwa razy, więc numer w kolejności listy odróżnia ich UID.
    licznik: dict[str, int] = {}
    wydarzenia: list[Wydarzenie] = []
    for wiersz in wiersze:
        numer = licznik.get(wiersz.wskazanie, 0) + 1
        licznik[wiersz.wskazanie] = numer
        wydarzenia.append(_wydarzenie(wiersz, numer))
    return tuple(wydarzenia)


def _wydarzenie(wiersz: TerminNaLiscie, numer: int) -> Wydarzenie:
    # UID zależy tylko od wskazania, więc zmiana nazwy, kwoty albo stanu nie tworzy drugiego wpisu w kalendarzu.
    skrot = hashlib.sha256(wiersz.wskazanie.encode("utf-8")).hexdigest()[:16]
    koncowka = "" if numer == 1 else f"-{numer}"
    dzien_ustawowy = wiersz.zobowiazanie.termin.dzien_ustawowy
    zrobione = wiersz.stan is StanTerminu.ZROBIONE
    return Wydarzenie(
        uid=f"termin-{dzien_ustawowy.isoformat()}-{skrot}{koncowka}@eliczydlo.pl",
        dzien=wiersz.dzien,
        tytul=f"Zrobione: {wiersz.nazwa}" if zrobione else wiersz.nazwa,
        opis=_opis(wiersz),
        przypomnienie=not zrobione,
    )


def _opis(wiersz: TerminNaLiscie) -> str:
    zdania: list[str] = []
    if wiersz.kwota is not None:
        zdania.append(f"Kwota {kwota_tekst(wiersz.kwota)} zł, {wiersz.opis_kwoty}.")
    if wiersz.powod_braku_kwoty is not None:
        zdania.append("Kwota nieznana.")
    dzien_ustawowy = wiersz.zobowiazanie.termin.dzien_ustawowy
    if dzien_ustawowy != wiersz.dzien:
        zdania.append(f"Termin z przepisu: {dzien_ustawowy:%d.%m.%Y}, przesunięty na dzień roboczy.")
    return " ".join(zdania)
