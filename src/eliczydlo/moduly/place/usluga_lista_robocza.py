"""Wybór listy płac dla ekwiwalentu: robocza lista miesiąca, nowa z podanym dniem albo ze wzoru poprzedniej listy.

Odczyt nic nie zapisuje. Zakładanie listy idzie przez `zaloz_liste`, w transakcji wołającego.
"""

from __future__ import annotations

import calendar
from datetime import date

from eliczydlo.moduly.place import baza_ekwiwalent as baza
from eliczydlo.moduly.place import baza_lista
from eliczydlo.moduly.place.dane_ekwiwalent import DaneTerminuWyplaty, ListaDlaZapisu
from eliczydlo.moduly.place.dane_lista import DodajListe
from eliczydlo.moduly.place.reguly_ekwiwalent import KLUCZ_TERMIN_WYPLATY_DNIA, WYBOR_TERMIN_WYPLATY
from eliczydlo.moduly.place.usluga_lista_wejscia import dodaj_liste
from eliczydlo.przepisy.kalendarz import czy_roboczy, poprzedni_roboczy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres


def termin_wyplaty_dzien(k: Kontekst, miesiac: Okres) -> date:
    """Ostatni dzień wypłaty wynagrodzenia za miesiąc należności (art. 85 KP), z przepisu."""
    wynik = policz(
        WYBOR_TERMIN_WYPLATY,
        DaneTerminuWyplaty(),
        cechy=k.firma.na_dzien(miesiac.do),
        na_dzien=miesiac.do,
        przepisy=k.przepisy,
    )
    termin = wynik.termin(KLUCZ_TERMIN_WYPLATY_DNIA)
    if termin is None:
        raise ValueError("Reguła terminu wypłaty bez terminu to błąd programu.")
    return termin.dzien


def lista_dla_zapisu(
    k: Kontekst, osoba_id: int, miesiac: Okres, lista_id: int | None, data_wyplaty: date | None
) -> ListaDlaZapisu:
    """Lista, na którą wpisuje się ekwiwalent. Wybór jest jawny, a brak wzoru daje odmowę, nie zgadywanie dnia."""
    if lista_id is not None:
        lista = baza_lista.wiersz(k.conn, baza_lista.LISTA, lista_id)
        if lista is None:
            raise Odmowa("place.brak_listy", "Nie ma listy płac o tym numerze.", "Wybierz listę z listy.", pole="lista_id")
        if lista["zatwierdzono"] is not None:
            raise Odmowa("place.lista_nie_robocza", "Ta lista jest już zatwierdzona.", "Utwórz korektę listy.", pole="lista_id")
        if str(lista["miesiac_naleznosci"]) != f"{miesiac.od:%Y-%m}":
            raise Odmowa(
                "place.lista_innego_miesiaca",
                "Ta lista jest za inny miesiąc.",
                "Wybierz listę z tego miesiąca.",
                pole="lista_id",
            )
        return ListaDlaZapisu(lista_id, date.fromisoformat(str(lista["data_wyplaty"])), nowa=False)

    robocze = baza.robocze_listy_miesiaca(k.conn, f"{miesiac.od:%Y-%m}")
    if len(robocze) > 1:
        raise Odmowa(
            "place.kilka_list_roboczych",
            "Ten miesiąc ma kilka roboczych list płac.",
            "Wybierz listę.",
            pole="lista_id",
        )
    if robocze:
        numer, wyplata = robocze[0]
        return ListaDlaZapisu(numer, date.fromisoformat(wyplata), nowa=False)

    if data_wyplaty is not None:
        return ListaDlaZapisu(None, data_wyplaty, nowa=True)
    wzor = _wzor_wyplaty(k, osoba_id, miesiac)
    if wzor is None:
        raise Odmowa(
            "place.brak_dnia_wyplaty",
            "Nie ma wcześniejszej listy, z której można wziąć dzień wypłaty.",
            "Wpisz dzień wypłaty.",
            pole="data_wyplaty",
        )
    return ListaDlaZapisu(None, wzor, nowa=True)


def zaloz_liste(k: Kontekst, lista: ListaDlaZapisu, miesiac: Okres) -> int:
    """Zakłada nową roboczą listę za miesiąc. Wołający trzyma transakcję, w której jest zapis ekwiwalentu."""
    wynik = dodaj_liste(
        k,
        DodajListe(miesiac_naleznosci=miesiac, data_wyplaty=lista.data_wyplaty, numer=None, nieobecnosci=False),
    )
    return wynik.id


def _wzor_wyplaty(k: Kontekst, osoba_id: int, miesiac: Okres) -> date | None:
    """Dzień wypłaty z ostatniej zatwierdzonej listy osoby: ten sam odstęp w miesiącach i ten sam dzień miesiąca.

    W krótszym miesiącu bierze się ostatni dzień, dzień wolny przesuwa się na poprzedni roboczy, a potem
    wybiera się wcześniejszy z tego dnia i terminu wypłaty wynagrodzenia.
    """
    wzor = baza.ostatnia_zatwierdzona_osoby(k.conn, osoba_id)
    if wzor is None:
        return None
    naleznosc, wyplata_iso = wzor
    wyplata = date.fromisoformat(wyplata_iso)
    odstep = (wyplata.year * 12 + wyplata.month - 1) - _miesiac_indeks(naleznosc)
    indeks = miesiac.od.year * 12 + (miesiac.od.month - 1) + odstep
    rok, miesiac_nr = divmod(indeks, 12)
    miesiac_nr += 1
    dzien = date(rok, miesiac_nr, min(wyplata.day, calendar.monthrange(rok, miesiac_nr)[1]))
    if not czy_roboczy(dzien):
        dzien = poprzedni_roboczy(dzien)
    return min(dzien, termin_wyplaty_dzien(k, miesiac))


def _miesiac_indeks(iso: str) -> int:
    rok, miesiac = iso.split("-")
    return int(rok) * 12 + int(miesiac) - 1
