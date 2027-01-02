"""Usługa zasiłku opiekuńczego: dzieli okres na miesiące i prowadzi limit dni w roku. Niczego nie zapisuje."""

from __future__ import annotations

from dataclasses import replace
from typing import assert_never

from eliczydlo.moduly.place import baza_nieobecnosci
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, RodzajOpieki, WierszNieobecnosci
from eliczydlo.moduly.place.dane_opieka import DaneOpieki, PolecenieOpieki, WykorzystaneDni
from eliczydlo.moduly.place.reguly_opieka import WYBOR_ZASILEK_OPIEKUNCZY, sprawdz_dni_ujemne
from eliczydlo.moduly.place.usluga_podstawa_zasilku import podstawa_dla
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def licz_opieke(k: Kontekst, p: PolecenieOpieki) -> tuple[Obliczenie, ...]:
    sprawdz_dni_ujemne(p.dni_u_innych)
    podstawa = podstawa_dla(k, p.umowa_id, p.okres.od, p.podstawa).kwota("podstawa_wymiaru").wartosc
    wyniki: list[Obliczenie] = []
    rok: int | None = None
    licznik = WykorzystaneDni(0, 0, 0)
    for miesiac in p.okres.miesiace():
        if miesiac.od.year != rok:
            # Licznik zaczyna się od nowa 1 stycznia, a dni u innych płatników liczą się w roku początku okresu.
            rok = miesiac.od.year
            licznik = _start_roku(k, p, rok)
        obliczenie = policz(
            WYBOR_ZASILEK_OPIEKUNCZY,
            DaneOpieki(
                rodzaj=p.rodzaj,
                okres=miesiac,
                podstawa=podstawa,
                urodzenie_dziecka=p.urodzenie_dziecka,
                inni_moga_zapewnic_opieke=p.inni_moga_zapewnic_opieke,
                wykorzystane=licznik,
            ),
            cechy=k.firma.na_dzien(miesiac.od),
            na_dzien=miesiac.od,
            przepisy=k.przepisy,
        )
        wyniki.append(obliczenie)
        licznik = _dodaj(licznik, p.rodzaj, int(obliczenie.kwota("dni_zasilku").wartosc))
    return tuple(wyniki)


def _start_roku(k: Kontekst, p: PolecenieOpieki, rok: int) -> WykorzystaneDni:
    wykorzystane = WykorzystaneDni(0, 0, 0)
    for wiersz in baza_nieobecnosci.czynne(k.conn, p.umowa_id, Okres.rok(rok), (KodNieobecnosci.K312,)):
        wykorzystane = _dodaj(wykorzystane, _rodzaj(wiersz), _dni_wiersza(wiersz))
    if rok == p.okres.od.year:
        wykorzystane = _suma(wykorzystane, p.dni_u_innych)
    return wykorzystane


def _rodzaj(wiersz: WierszNieobecnosci) -> RodzajOpieki:
    if wiersz.rodzaj_opieki is None:
        raise ValueError(f"Wiersz zasiłku opiekuńczego {wiersz.id} nie ma rodzaju opieki.")
    return wiersz.rodzaj_opieki


def _dni_wiersza(wiersz: WierszNieobecnosci) -> int:
    # Wiersz wypłacany przez ZUS nie ma dni, bo ZUS je wypłaca poza programem. Zasiłek liczy dni kalendarzowe,
    # więc brakujące dni to cały okres wiersza.
    if wiersz.dni is not None:
        return wiersz.dni
    return (wiersz.okres.do - wiersz.okres.od).days + 1


def _dodaj(w: WykorzystaneDni, rodzaj: RodzajOpieki, dni: int) -> WykorzystaneDni:
    match rodzaj:
        case RodzajOpieki.DZIECKO_DO_8 | RodzajOpieki.CHORE_DZIECKO_DO_14:
            return replace(w, dzieci=w.dzieci + dni)
        case RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A | RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2B:
            return replace(w, niepelnosprawne=w.niepelnosprawne + dni)
        case RodzajOpieki.INNY_CZLONEK:
            return replace(w, inni=w.inni + dni)
        case _:
            assert_never(rodzaj)


def _suma(a: WykorzystaneDni, b: WykorzystaneDni) -> WykorzystaneDni:
    return WykorzystaneDni(dzieci=a.dzieci + b.dzieci, niepelnosprawne=a.niepelnosprawne + b.niepelnosprawne, inni=a.inni + b.inni)
