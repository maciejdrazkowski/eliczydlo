"""Usługa chorobowego: dzieli niezdolność na miesiące, składa dni z roku i zapisuje oświadczenie roku poza programem.

Niczego nie liczy sama: kwoty daje reguła. Zapis oświadczenia idzie przez rdzen, a tu tylko sprawdza dane.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import assert_never

from eliczydlo.moduly.place.dane_choroba import Chorobowe, DaneChoroby, PolecenieChoroby, ZapiszDniChorobowe
from eliczydlo.moduly.place.dane_odczyty import NieobecnoscRsa
from eliczydlo.moduly.place.dane_podstawa_zasilku import TytulZasilku
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy, UmowaPlacowa
from eliczydlo.moduly.place.reguly_choroba import WYBOR_SWIADCZENIA_CHOROBOWEGO
from eliczydlo.moduly.place.usluga_odczyty import nieobecnosci_331
from eliczydlo.moduly.place.usluga_podstawa_zasilku import podstawa_dla
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenie, zapisz_oswiadczenie
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

RODZAJ_DNI_CHOROBOWYCH = "place.dni_chorobowe_roku"
KOD_POZA_PROGRAMEM = "poza_programem"


def licz_chorobe(k: Kontekst, p: PolecenieChoroby) -> tuple[Obliczenie, ...]:
    wybrana = umowa(k, p.umowa_id, p.okres.od)
    dane_osoby = usluga_osoby.osoba(k, wybrana.osoba_id)
    tytul = _tytul(wybrana.rodzaj)
    chorobowe = _chorobowe(wybrana)
    podstawa = podstawa_dla(k, p.umowa_id, p.okres.od, p.podstawa).kwota("podstawa_wymiaru").wartosc

    wyniki: list[Obliczenie] = []
    wynagrodzone_w_roku = 0
    rok: int | None = None
    zuzyty_okres = p.dni_okresu_zasilkowego
    bez_prawa = p.dni_bez_prawa
    for czesc in _miesiace(p.okres):
        flaga = _flaga_roku(p, czesc)
        if czesc.od.year != rok:
            # Dni z poprzednich miesięcy tej niezdolności jeszcze nie są na listach, więc liczy się je tu, w miesiącach.
            rok = czesc.od.year
            wynagrodzone_w_roku = dni_chorobowego_w_roku(k, wybrana.osoba_id, czesc.od)
        d = DaneChoroby(
            tytul=tytul,
            przyczyna=p.przyczyna,
            okres=czesc,
            data_urodzenia=dane_osoby.data_urodzenia,
            poczatek_ubezpieczenia=wybrana.okno.od,
            chorobowe=chorobowe,
            bez_wyczekiwania=p.bez_wyczekiwania,
            dni_wynagrodzenia_w_roku=wynagrodzone_w_roku,
            zasilek_trwa_z_poprzedniego_roku=flaga,
            dni_okresu_zasilkowego=zuzyty_okres,
            dni_bez_prawa=bez_prawa,
            podstawa=podstawa,
            stawka_zakladowa=p.stawka_zakladowa,
        )
        o = policz(
            WYBOR_SWIADCZENIA_CHOROBOWEGO, d, cechy=k.firma.na_dzien(czesc.od), na_dzien=czesc.od, przepisy=k.przepisy,
        )
        wyniki.append(o)
        wynagrodzone = _dni(o, "dni_wynagrodzenia")
        utrata = _dni(o, "dni_utraty")
        wyczekiwanie = _dni(o, "dni_wyczekiwania")
        wynagrodzone_w_roku += wynagrodzone
        # Wynagrodzenie, dni z art. 16 i 17 oraz dni zasiłku zużywają okres zasiłkowy. Wyczekiwanie nie.
        zuzyty_okres += wynagrodzone + utrata + _dni(o, "dni_zasilku")
        bez_prawa = max(0, bez_prawa - wyczekiwanie - utrata)
    return tuple(wyniki)


def dni_chorobowego_w_roku(k: Kontekst, osoba_id: int, przed: date) -> int:
    """Dni wynagrodzenia chorobowego tego roku przed datą: z list płac (kod 331) i z oświadczenia poza programem."""
    rok = przed.year
    dni = 0
    widziane: set[int] = set()
    # Listy wypłacone w styczniu do marca następnego roku zawierają dni tego roku.
    for miesiac in _miesiace(Okres(date(rok, 1, 1), date(rok + 1, 3, 31))):
        for n in nieobecnosci_331(k, miesiac):
            if n.osoba_id != osoba_id or n.id in widziane:
                continue
            widziane.add(n.id)
            if n.okres.od.year == rok and n.okres.do < przed:
                dni += _dni_nieobecnosci(n)
    wpis = oswiadczenie(k, RODZAJ_DNI_CHOROBOWYCH, KOD_POZA_PROGRAMEM, _rok(rok), osoba_id)
    if wpis is None:
        raise Odmowa(
            "place.brak_dni_chorobowych",
            "Nie wiadomo, ile dni chorobowego ta osoba miała w tym roku poza programem.",
            "Wpisz liczbę dni, także 0.",
            pole="umowa_id",
        )
    return dni + int(wpis.wartosc)


def zapisz_dni_chorobowe(k: Kontekst, p: ZapiszDniChorobowe) -> int:
    if p.dni < 0:
        raise Odmowa("place.dni_ujemne", "Liczba dni nie może być ujemna.", "Popraw liczbę dni.", pole="dni")
    return zapisz_oswiadczenie(k, RODZAJ_DNI_CHOROBOWYCH, KOD_POZA_PROGRAMEM, _rok(p.rok), str(p.dni), None, p.osoba_id)


def _flaga_roku(p: PolecenieChoroby, czesc: Okres) -> bool | None:
    # Pytanie dotyczy tylko miesiąca, w którym niezdolność przechodzi przez pierwszy dzień roku.
    if czesc.od != date(czesc.od.year, 1, 1):
        return None
    if p.zasilek_trwa_z_poprzedniego_roku is None:
        raise Odmowa(
            "place.przelom_roku",
            "Choroba trwała 31 grudnia. Program musi wiedzieć, czy pracownik miał wtedy zasiłek.",
            "Zaznacz, czy zasiłek trwa z poprzedniego roku.",
            pole="zasilek_trwa_z_poprzedniego_roku",
        )
    return p.zasilek_trwa_z_poprzedniego_roku


def _chorobowe(u: UmowaPlacowa) -> Chorobowe:
    if Skladka.CHOROBOWE not in u.skladki:
        raise Odmowa(
            "place.chorobowe_bez_skladki",
            "Umowa nie ma składki chorobowej, więc zasiłek chorobowy nie przysługuje.",
            "Sprawdź składki umowy.",
            pole="umowa_id",
        )
    if u.rodzaj is RodzajUmowy.UMOWA_O_PRACE:
        return Chorobowe.OBOWIAZKOWE
    return Chorobowe.DOBROWOLNE


def _tytul(rodzaj: RodzajUmowy) -> TytulZasilku:
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            return TytulZasilku.PRACOWNIK
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO | RodzajUmowy.POWOLANIE:
            return TytulZasilku.NIEPRACOWNIK
        case _:
            assert_never(rodzaj)


def _miesiace(okres: Okres) -> tuple[Okres, ...]:
    wynik: list[Okres] = []
    poczatek = okres.od
    while poczatek <= okres.do:
        koniec_miesiaca = date(poczatek.year, poczatek.month, calendar.monthrange(poczatek.year, poczatek.month)[1])
        koniec = min(okres.do, koniec_miesiaca)
        wynik.append(Okres(poczatek, koniec))
        poczatek = koniec + timedelta(days=1)
    return tuple(wynik)


def _rok(rok: int) -> Okres:
    return Okres(date(rok, 1, 1), date(rok, 12, 31))


def _dni(o: Obliczenie, klucz: str) -> int:
    return int(o.kwota(klucz).wartosc)


def _dni_nieobecnosci(n: NieobecnoscRsa) -> int:
    if n.dni is None:
        raise ValueError(f"Nieobecność 331 {n.id} nie ma liczby dni.")
    return n.dni
