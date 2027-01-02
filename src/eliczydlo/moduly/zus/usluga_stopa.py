"""Stopa wypadkowa składek społecznych: stopa firmy z listy płac i dane stopy osoby z jej okresu ubezpieczenia."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_spoleczne import DaneStopyWypadkowej
from eliczydlo.moduly.zus.reguly_spoleczne import WYBOR_STOPA_WYPADKOWEJ
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def stopa_firmy(k: Kontekst, dzien: date) -> Obliczenie:
    dane = place_osoba.dane_wypadkowe(k, dzien)
    return policz(
        WYBOR_STOPA_WYPADKOWEJ,
        DaneStopyWypadkowej(dane.liczba_ubezpieczonych, dane.stopa_z_zus),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def dane_stopy_osoby(k: Kontekst, osoba_id: int, dzien: date) -> DaneStopyWypadkowej:
    if k.firma.na_dzien(dzien).forma is Forma.JDG:
        # Właściciel JDG i jego osoby współpracujące liczą się w liczbie ubezpieczonych firmy z listy płac.
        dane = place_osoba.dane_wypadkowe(k, dzien)
        return DaneStopyWypadkowej(dane.liczba_ubezpieczonych, dane.stopa_z_zus)
    # Wspólnik spółki jest osobnym płatnikiem, więc liczy tylko siebie i osoby współpracujące ze sobą.
    platnik = _platnik(k, osoba_id, dzien)
    wspolpracujacy = usluga_kartoteka.wspolpracujacy(k, platnik, Okres.miesiac(dzien.year, dzien.month))
    return DaneStopyWypadkowej(1 + len(wspolpracujacy), None)


def _platnik(k: Kontekst, osoba_id: int, dzien: date) -> int:
    na_dzien = Okres(dzien, dzien)
    if usluga_kartoteka.okresy_wspolnika(k, osoba_id, na_dzien):
        return osoba_id
    for okres in usluga_kartoteka.okresy(k, osoba_id, na_dzien):
        if okres.wspolpracuje_z_osoba_id is not None:
            return okres.wspolpracuje_z_osoba_id
    raise Odmowa(
        "zus.brak_wspolnika_wspolpracujacej",
        "Nie wskazano, z którym wspólnikiem ta osoba współpracuje.",
        "Popraw okres tej osoby i wybierz wspólnika.",
        pole="wspolpracuje_z",
    )
