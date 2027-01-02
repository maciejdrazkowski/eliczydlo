"""Ulgi sprzed programu: wpis całej kwoty z roku rozliczonego poza programem i jego cofnięcie."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.pit import baza, usluga_ulgi
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import CofnijHistorie, WpiszHistorie, ZapisanaHistoria
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

# Odmowy zapisu i cofania, każda jako trójka kod, komunikat, co dalej.
_HISTORIA_ROK = (
    "pit.ulga_historia_rok",
    "Ten rok rozliczysz w programie.",
    "Wpisz tylko lata rozliczone poza programem.",
)
_HISTORIA_BR = (
    "pit.ulga_historia_br",
    "Ulgę badawczo-rozwojową wpisuje się osobno.",
    "Użyj „Wpisz resztę ulgi”.",
)
_TERMO_BRAK_PIERWSZEGO = (
    "pit.termo_brak_pierwszego_roku",
    "Podaj rok pierwszego wydatku na te prace.",
    "Znajdziesz go na najstarszej fakturze.",
)
_KWOTA_UJEMNA = (
    "pit.ulga_kwota_ujemna",
    "Kwota nie może być ujemna.",
    "Wpisz kwotę od zera w górę.",
)
_BRAK_WPISU = (
    "pit.ulga_brak_wpisu",
    "Tego wpisu nie ma albo już go cofnięto.",
    "Wybierz wpis z listy.",
)
# Zeznania roku, po których wpis sprzed programu nie może już dopisać odliczeń do tego roku.
_RODZAJE_ZEZNANIA = ("PIT-36", "PIT-36L", "PIT-28")

KODY_ODMOW: tuple[str, ...] = (
    "pit.ulga_historia_rok",
    "pit.ulga_historia_br",
    "pit.termo_brak_pierwszego_roku",
    "pit.ulga_kwota_ujemna",
    "pit.ulga_brak_wpisu",
)


def _zeznanie_zapisane(k: Kontekst, rok: int, osoba_id: int | None) -> bool:
    # Rok rozliczony w zeznaniu z programu ma własne odliczenia, więc wpis sprzed programu by go zmienił.
    okres = Okres.rok(rok)
    return any(usluga_zlozenia.deklaracje(k, rodzaj, okres, osoba_id) for rodzaj in _RODZAJE_ZEZNANIA)


def wpisz_historie(k: Kontekst, w: WpiszHistorie) -> ZapisanaHistoria:
    """Wpisuje kwotę ulgi z roku powstania i część już odliczoną poza programem."""
    if w.ulga is Ulga.BR:
        raise Odmowa(*_HISTORIA_BR, pole="ulga")
    if w.rok_powstania >= k.zegar.dzis().year:
        raise Odmowa(*_HISTORIA_ROK, pole="rok_powstania")
    if w.ulga is Ulga.TERMOMODERNIZACJA:
        if w.rok_pierwszego_wydatku is None:
            raise Odmowa(*_TERMO_BRAK_PIERWSZEGO, pole="rok_pierwszego_wydatku")
        rok_liczenia = w.rok_pierwszego_wydatku
    else:
        rok_liczenia = w.rok_powstania
    if w.odliczono < 0:
        raise Odmowa(*_KWOTA_UJEMNA, pole="odliczono")
    osoba_id = usluga_ulgi.osoba_do_zapisu(k, w.rok_powstania, w.wspolnik_id)
    if _zeznanie_zapisane(k, w.rok_powstania, osoba_id):
        raise Odmowa(*_HISTORIA_ROK, pole="rok_powstania")
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.ulga_historia_wpisz")
        kwota_id = usluga_ulgi.zapisz_kwote_ulgi(k, w.ulga, w.rok_powstania, rok_liczenia, osoba_id, w.kwota)
        if w.odliczono > 0:
            # Odliczenie idzie na rok powstania, bo tam ulga została poniesiona poza programem.
            usluga_ulgi.zapisz_odliczenie_ulgi(k, kwota_id, w.rok_powstania, w.odliczono)
    return ZapisanaHistoria(kwota_id, w.kwota - w.odliczono, "Zapisano ulgę sprzed programu.")


def cofnij_historie(k: Kontekst, c: CofnijHistorie) -> ZapisanaHistoria:
    """Cofa wpis ulgi sprzed programu razem z jego odliczeniem z roku powstania."""
    wiersz = baza.wczytaj_kwote_ulgi(k.conn, c.ulga_kwota_id)
    if wiersz is None or not baza.kwota_ulgi_czynna(k.conn, c.ulga_kwota_id):
        raise Odmowa(*_BRAK_WPISU, pole="ulga_kwota_id")
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.ulga_historia_cofnij")
        # Odliczenie z roku powstania należy do wpisu, więc cofa się je przed kwotą.
        # Odliczenie z programu blokuje cofnięcie kwoty, a wtedy cała zmiana się wycofuje.
        for odliczenie_id in baza.czynne_odliczenia_ulgi_roku(k.conn, c.ulga_kwota_id, wiersz.rok_powstania):
            usluga_ulgi.cofnij_odliczenie_ulgi(k, odliczenie_id, c.powod)
        cofniecie_id = usluga_ulgi.cofnij_kwote_ulgi(k, c.ulga_kwota_id, c.powod)
    return ZapisanaHistoria(cofniecie_id, Decimal(0), "Cofnięto ulgę sprzed programu.")
