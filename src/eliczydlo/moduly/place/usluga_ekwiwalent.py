"""Ekwiwalent za niewykorzystany urlop: liczenie, podgląd, zapis i usunięcie z listy płac, zobowiązania.

Liczenie i podgląd nic nie zapisują. Zapis idzie w jednej transakcji, a listę zakłada się dopiero po udanym liczeniu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.place import baza_ekwiwalent as baza
from eliczydlo.moduly.place import baza_lista
from eliczydlo.moduly.place.dane_ekwiwalent import (
    DaneEkwiwalentu,
    DaneTerminuEkwiwalentu,
    ListaDlaZapisu,
    PodgladEkwiwalentu,
    PoliczEkwiwalent,
    UsunEkwiwalent,
    ZapiszEkwiwalent,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.podstawy import KP_171_4, KP_171_5
from eliczydlo.moduly.place.reguly_ekwiwalent import (
    KLUCZ_EKWIWALENT,
    KLUCZ_NORMA,
    KLUCZ_PODSTAWA,
    KLUCZ_TERMIN,
    KLUCZ_WSPOLCZYNNIK,
    WYBOR_EKWIWALENTU,
    WYBOR_TERMIN_EKWIWALENTU,
)
from eliczydlo.moduly.place.usluga_lista_robocza import lista_dla_zapisu, zaloz_liste
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.moduly.place.usluga_umowy_odczyt import dzien_ustania
from eliczydlo.przepisy.kalendarz import dni_wolne
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Zaokraglenie, na_grosze, z_groszy, zaokraglij
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

_NIEDZIELA = 6
_SOBOTA = 5
_DZIESIEC_MIEJSC = Decimal("0.0000000001")


def policz_ekwiwalent(k: Kontekst, p: PoliczEkwiwalent) -> Obliczenie:
    u = umowa(k, p.umowa_id, p.ustanie)
    if u.norma_dobowa is None:
        raise Odmowa(
            "place.brak_normy_dobowej",
            "Umowa nie ma dobowej normy czasu pracy.",
            "Uzupełnij normę w umowie, na przykład 8.",
            pole="umowa_id",
        )
    if u.wymiar_licznik is None or u.wymiar_mianownik is None:
        raise Odmowa("place.brak_wymiaru", "Umowa nie ma wymiaru etatu.", "Uzupełnij wymiar w umowie.", pole="umowa_id")
    rok = p.ustanie.year
    dni = _dni_roku(rok)
    dane = DaneEkwiwalentu(
        stale=p.stale,
        zmienne=p.zmienne,
        dluzsze=p.dluzsze,
        dni_roku=len(dni),
        niedziele=sum(1 for dzien in dni if dzien.weekday() == _NIEDZIELA),
        # Święta liczy się bez niedziel, bo każdą niedzielę odjęto już osobno.
        swieta=sum(1 for dzien in dni_wolne(rok) if dzien.weekday() != _NIEDZIELA),
        dni_wolne_z_rozkladu=(
            sum(1 for dzien in dni if dzien.weekday() == _SOBOTA)
            if p.dni_wolne_z_rozkladu is None
            else p.dni_wolne_z_rozkladu
        ),
        etat_licznik=u.wymiar_licznik,
        etat_mianownik=u.wymiar_mianownik,
        norma_dobowa=u.norma_dobowa,
        godziny=p.godziny,
    )
    return policz(WYBOR_EKWIWALENTU, dane, cechy=k.firma.na_dzien(p.ustanie), na_dzien=p.ustanie, przepisy=k.przepisy)


def podglad_zapisz_ekwiwalent(k: Kontekst, p: ZapiszEkwiwalent) -> PodgladEkwiwalentu:
    o = policz_ekwiwalent(k, p.polecenie)
    u = umowa(k, p.polecenie.umowa_id, p.polecenie.ustanie)
    lista = lista_dla_zapisu(
        k, u.osoba_id, _miesiac_ustania(p.polecenie.ustanie), p.lista_id, p.data_wyplaty,
    )
    termin = _termin(k, p.polecenie.umowa_id, p.polecenie.ustanie)
    uwagi = ("Dzień wypłaty jest po terminie ekwiwalentu.",) if lista.data_wyplaty > termin else ()
    return PodgladEkwiwalentu(
        obliczenie=o,
        kwota=_kwota(o, KLUCZ_EKWIWALENT),
        lista_id=lista.lista_id,
        nowa_lista=lista.nowa,
        data_wyplaty=lista.data_wyplaty,
        termin=termin,
        uwagi=uwagi,
    )


def zapisz_ekwiwalent(k: Kontekst, p: ZapiszEkwiwalent) -> int:
    # Podgląd liczy i wybiera listę przed zapisem, więc odmowa nie zostawia pustej listy.
    podglad = podglad_zapisz_ekwiwalent(k, p)
    o = podglad.obliczenie
    miesiac = _miesiac_ustania(p.polecenie.ustanie)
    with _zapis(k):
        lista_id = (
            zaloz_liste(k, ListaDlaZapisu(None, podglad.data_wyplaty, nowa=True), miesiac)
            if podglad.lista_id is None
            else podglad.lista_id
        )
        wartosci: dict[str, SqlWartosc] = {
            "lista_plac_id": lista_id,
            "umowa_placowa_id": p.polecenie.umowa_id,
            "dni": None,
            "godziny": format(p.polecenie.godziny, "f"),
            "norma_dobowa": format(_kwota(o, KLUCZ_NORMA), "f"),
            "wspolczynnik": format(_kwota(o, KLUCZ_WSPOLCZYNNIK).quantize(_DZIESIEC_MIEJSC), "f"),
            "podstawa_gr": na_grosze(zaokraglij(_kwota(o, KLUCZ_PODSTAWA), Zaokraglenie.GROSZ_OD_POLOWY)),
            "w_tym_kwota_gr": na_grosze(podglad.kwota),
        }
        wiersz_id = baza_lista.wstaw(k.conn, baza_lista.EKWIWALENT, wartosci, k.zegar.teraz())
        dziennik.zapisz(k, "place.ekwiwalent_zapisz", baza_lista.EKWIWALENT, wiersz_id, None, {**wartosci, "id": wiersz_id})
    return lista_id


def usun_ekwiwalent(k: Kontekst, p: UsunEkwiwalent) -> None:
    with _zapis(k):
        lista = baza_lista.wiersz(k.conn, baza_lista.LISTA, p.lista_id)
        if lista is None:
            raise Odmowa("place.brak_listy", "Nie ma listy płac o tym numerze.", "Wybierz listę z listy.", pole="lista_id")
        if lista["zatwierdzono"] is not None:
            raise Odmowa("place.lista_nie_robocza", "Ta lista jest już zatwierdzona.", "Utwórz korektę listy.", pole="lista_id")
        przed = baza_lista.wiersz_listy_umowy(k.conn, baza_lista.EKWIWALENT, p.lista_id, p.umowa_id)
        if przed is None:
            raise Odmowa(
                "place.ekwiwalent_brak",
                "Ta umowa nie ma ekwiwalentu na tej liście.",
                "Wybierz listę z ekwiwalentem tej umowy.",
                pole="umowa_id",
            )
        wiersz_id = baza.liczba(przed["id"])
        baza_lista.usun(k.conn, baza_lista.EKWIWALENT, wiersz_id)
        dziennik.zapisz(k, "place.ekwiwalent_usun", baza_lista.EKWIWALENT, wiersz_id, przed, None)


def zobowiazania_ekwiwalent(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Ekwiwalenty z godzinami na roboczych listach umów o pracę, których termin wypada w okresie.

    Wpis przeniesiony bez godzin nie ma dnia ustania w danych programu, więc terminu nie zgłasza się wcale.
    """
    wynik: list[Zobowiazanie] = []
    for wpis_id, umowa_id, grosze in baza.ekwiwalenty_na_roboczych(k.conn):
        ustanie = dzien_ustania(k, umowa_id)
        if ustanie is None:
            continue
        if umowa(k, umowa_id, ustanie).rodzaj is not RodzajUmowy.UMOWA_O_PRACE:
            continue
        termin = _termin(k, umowa_id, ustanie)
        if not okres.od <= termin <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz="place.ekwiwalent",
                nazwa=f"Ekwiwalent za urlop, umowa nr {umowa_id}",
                kwota=z_groszy(grosze),
                termin=Termin(
                    klucz=KLUCZ_TERMIN,
                    nazwa="Termin wypłaty ekwiwalentu",
                    najwczesniej=None,
                    dzien_ustawowy=termin,
                    dzien=termin,
                    podstawy=(KP_171_4, KP_171_5),
                ),
                encja="place.ekwiwalent",
                encja_id=str(wpis_id),
            )
        )
    return tuple(wynik)


def _termin(k: Kontekst, umowa_id: int, ustanie: date) -> date:
    o = policz(
        WYBOR_TERMIN_EKWIWALENTU,
        DaneTerminuEkwiwalentu(ustanie=ustanie, dzien_wyplaty_firmy=_dzien_wyplaty_firmy(k, umowa_id, ustanie)),
        cechy=k.firma.na_dzien(ustanie),
        na_dzien=ustanie,
        przepisy=k.przepisy,
    )
    wartosc = o.ustalenie(KLUCZ_TERMIN).wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Termin ekwiwalentu bez daty to błąd programu.")
    return wartosc


def _dzien_wyplaty_firmy(k: Kontekst, umowa_id: int, ustanie: date) -> date | None:
    """Dzień wypłaty wynagrodzenia za miesiąc ustania, z listy, na której jest umowa. Brak listy to brak dnia."""
    wartosc = baza.wyplata_firmy(k.conn, umowa_id, f"{ustanie:%Y-%m}")
    return None if wartosc is None else date.fromisoformat(wartosc)


def _miesiac_ustania(ustanie: date) -> Okres:
    return Okres.miesiac(ustanie.year, ustanie.month)


def _kwota(o: Obliczenie, klucz: str) -> Decimal:
    return o.kwota(klucz).wartosc


def _dni_roku(rok: int) -> tuple[date, ...]:
    pierwszy = date(rok, 1, 1)
    liczba = (date(rok + 1, 1, 1) - pierwszy).days
    return tuple(pierwszy + timedelta(days=n) for n in range(liczba))


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`, a obcy błąd idzie dalej bez zmiany."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
