"""Zapisy listy płac: dodanie i usunięcie listy, pozycji i nieobecności 331, ewidencja i podpowiedź godzin.

Każdy zapis idzie w jednej transakcji z dziennikiem i sprawdza, że lista jest robocza. Zatwierdzona lista
zmienia się tylko korektą, więc zapis do niej dostaje odmowę, zanim dotknie bazy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from eliczydlo.moduly.place import baza_lista as baza
from eliczydlo.moduly.place.baza_nieobecnosci import sprawdz_nakladanie
from eliczydlo.moduly.place.dane_lista import DodajListe, WynikListy, ZapiszEwidencje
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.przepisy.kalendarz import dni_wolne
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

# Norma dnia pracy w godzinach. Święto poza niedzielą zdejmuje z normy jeden dzień.
_GODZIN_W_DNIU = 8
_DOBA = 24
_PIATEK = 4
_NIEDZIELA = 6


def dodaj_liste(k: Kontekst, p: DodajListe) -> WynikListy:
    okres = p.miesiac_naleznosci
    _sprawdz_miesiac(okres)
    if p.data_wyplaty < okres.od:
        raise Odmowa(
            "place.wyplata_przed_miesiacem",
            "Data wypłaty jest wcześniejsza niż miesiąc należności.",
            "Popraw rok albo miesiąc.",
            pole="data_wyplaty",
        )
    with _zapis(k):
        wartosci: dict[str, SqlWartosc] = {
            "miesiac_naleznosci": f"{okres.od:%Y-%m}",
            "data_wyplaty": p.data_wyplaty.isoformat(),
            "numer": p.numer,
            "nieobecnosci": "wystepuja" if p.nieobecnosci else "brak",
            "dodatkowa": int(p.dodatkowa),
        }
        lista_id = baza.wstaw(k.conn, baza.LISTA, wartosci, k.zegar.teraz())
        dziennik.zapisz(k, "place.lista_dodaj", baza.LISTA, lista_id, None, {**wartosci, "id": lista_id})
    return WynikListy(lista_id, f"Dodano listę płac za {okres.od:%m.%Y}.")


def usun_pozycje(k: Kontekst, pozycja_id: int) -> None:
    with _zapis(k):
        pozycja = baza.wiersz(k.conn, baza.POZYCJA, pozycja_id)
        if pozycja is None:
            raise Odmowa(
                "place.brak_pozycji",
                "Nie ma pozycji o tym numerze.",
                "Wybierz pozycję z listy.",
                pole="pozycja_id",
            )
        _robocza(k, _liczba(pozycja["lista_plac_id"]))
        _usun_wiersze(k, baza.SKLADNIK, "pozycja_id", pozycja_id, "place.lista_pozycja_usun")
        _usun_wiersze(k, baza.POZYCJA, "id", pozycja_id, "place.lista_pozycja_usun")


def usun_liste(k: Kontekst, lista_id: int) -> None:
    with _zapis(k):
        _robocza(k, lista_id)
        for tabela in (baza.SKLADNIK, baza.POZYCJA, baza.EKWIWALENT, baza.EWIDENCJA, baza.NIEOBECNOSC):
            _usun_wiersze(k, tabela, "lista_plac_id", lista_id, "place.lista_usun")
        _usun_wiersze(k, baza.LISTA, "id", lista_id, "place.lista_usun")


def ustaw_nieobecnosci(k: Kontekst, lista_id: int, wystepuja: bool) -> None:
    with _zapis(k):
        lista = _robocza(k, lista_id)
        wartosc = "wystepuja" if wystepuja else "brak"
        baza.zmien(k.conn, baza.LISTA, lista_id, {"nieobecnosci": wartosc})
        po = {**lista, "nieobecnosci": wartosc}
        dziennik.zapisz(k, "place.lista_nieobecnosci", baza.LISTA, lista_id, lista, po)


def zapisz_ewidencje(k: Kontekst, p: ZapiszEwidencje) -> int:
    with _zapis(k):
        lista = _robocza(k, p.lista_id)
        okres = _miesiac_listy(lista)
        if p.godziny_przepracowane < 0:
            raise Odmowa(
                "place.godziny_ewidencji_ujemne",
                "Godziny nie mogą być ujemne.",
                "Popraw liczbę godzin.",
                pole="godziny_przepracowane",
            )
        if p.godziny_przepracowane > _DOBA * _dni(okres):
            raise Odmowa(
                "place.za_duzo_godzin",
                "Miesiąc nie ma tylu godzin.",
                "Popraw liczbę godzin.",
                pole="godziny_przepracowane",
            )
        wartosci: dict[str, SqlWartosc] = {
            "godziny_przepracowane": format(p.godziny_przepracowane, "f"),
            "godziny_wymiaru": format(p.godziny_wymiaru, "f"),
            "dni_przepracowane": p.dni_przepracowane,
            "dni_wymiaru": p.dni_wymiaru,
        }
        # Zapis zastępuje poprzedni wiersz tej samej umowy na liście, a nie dokłada drugiego.
        poprzedni = baza.wiersz_listy_umowy(k.conn, baza.EWIDENCJA, p.lista_id, p.umowa_id)
        if poprzedni is None:
            wiersz_id = baza.wstaw(
                k.conn,
                baza.EWIDENCJA,
                {"lista_plac_id": p.lista_id, "umowa_placowa_id": p.umowa_id, **wartosci},
                k.zegar.teraz(),
            )
            dziennik.zapisz(k, "place.ewidencja_zapisz", baza.EWIDENCJA, wiersz_id, None, wartosci)
            return wiersz_id
        wiersz_id = _liczba(poprzedni["id"])
        baza.zmien(k.conn, baza.EWIDENCJA, wiersz_id, wartosci)
        dziennik.zapisz(k, "place.ewidencja_zapisz", baza.EWIDENCJA, wiersz_id, poprzedni, {**poprzedni, **wartosci})
        return wiersz_id


def wymiar_godzin(k: Kontekst, umowa_id: int, miesiac: Okres) -> Decimal | None:
    """Podpowiedź godzin: osiem godzin za dzień od poniedziałku do piątku minus osiem za święto poza niedzielą,
    razy wymiar etatu z warunków umowy na ostatni dzień miesiąca. Umowa bez wymiaru daje `None`.
    """
    u = umowa(k, umowa_id, miesiac.do)
    if u.wymiar_licznik is None or u.wymiar_mianownik is None:
        return None
    godziny = Decimal(_norma_godzin(miesiac))
    return godziny * u.wymiar_licznik / u.wymiar_mianownik


def dodaj_nieobecnosc_331(
    k: Kontekst, lista_id: int, umowa_id: int, okres: Okres, dni: int, kwota: Decimal, podstawa: Decimal
) -> int:
    with _zapis(k):
        _robocza(k, lista_id)
        sprawdz_nakladanie(k, umowa_id, okres)
        wartosci: dict[str, SqlWartosc] = {
            "lista_plac_id": lista_id,
            "umowa_placowa_id": umowa_id,
            "kod_swiadczenia": "331",
            "od": okres.od.isoformat(),
            "do": okres.do.isoformat(),
            "liczba_dni": dni,
            "w_tym_kwota_gr": na_grosze(kwota),
            "podstawa_wymiaru_gr": na_grosze(podstawa),
        }
        wiersz_id = baza.wstaw(k.conn, baza.NIEOBECNOSC, wartosci, k.zegar.teraz())
        dziennik.zapisz(k, "place.nieobecnosc_331_dodaj", baza.NIEOBECNOSC, wiersz_id, None, {**wartosci, "id": wiersz_id})
    return wiersz_id


def _norma_godzin(miesiac: Okres) -> int:
    """Osiem godzin za każdy dzień od poniedziałku do piątku, minus osiem za każde święto poza niedzielą."""
    dni = [miesiac.od + timedelta(days=n) for n in range(_dni(miesiac))]
    swieta = dni_wolne(miesiac.od.year) | dni_wolne(miesiac.do.year)
    robocze = sum(1 for dzien in dni if dzien.weekday() <= _PIATEK)
    swieta_bez_niedzieli = sum(1 for dzien in dni if dzien in swieta and dzien.weekday() != _NIEDZIELA)
    return _GODZIN_W_DNIU * (robocze - swieta_bez_niedzieli)


def _robocza(k: Kontekst, lista_id: int) -> dict[str, SqlWartosc]:
    lista = baza.wiersz(k.conn, baza.LISTA, lista_id)
    if lista is None:
        raise Odmowa("place.brak_listy", "Nie ma listy płac o tym numerze.", "Wybierz listę z listy.", pole="lista_id")
    if lista["zatwierdzono"] is not None:
        raise Odmowa("place.lista_nie_robocza", "Ta lista jest już zatwierdzona.", "Utwórz korektę listy.", pole="lista_id")
    return lista


def sprawdz_robocza(k: Kontekst, lista_id: int) -> None:
    """Odmowa, gdy listy nie ma albo jest zatwierdzona. Zapis zasiłku z `lista_id` woła ją przed pierwszym wierszem."""
    _robocza(k, lista_id)


def _usun_wiersze(k: Kontekst, tabela: str, kolumna: str, wartosc: int, operacja: str) -> None:
    """Usuwa wiersze tabeli i zapisuje każdy w dzienniku, żeby po usunięciu zostało, co było."""
    for przed in baza.wiersze(k.conn, tabela, kolumna, wartosc):
        wiersz_id = _liczba(przed["id"])
        baza.usun(k.conn, tabela, wiersz_id)
        dziennik.zapisz(k, operacja, tabela, wiersz_id, przed, None)


def _sprawdz_miesiac(okres: Okres) -> None:
    if Okres.miesiac(okres.od.year, okres.od.month) != okres:
        raise ValueError("Lista płac dotyczy jednego pełnego miesiąca.")


def _miesiac_listy(lista: dict[str, SqlWartosc]) -> Okres:
    rok, miesiac = (int(czesc) for czesc in str(lista["miesiac_naleznosci"]).split("-"))
    return Okres.miesiac(rok, miesiac)


def _dni(okres: Okres) -> int:
    return (okres.do - okres.od).days + 1


def _liczba(wartosc: SqlWartosc) -> int:
    if not isinstance(wartosc, int):
        raise ValueError(f"Oczekiwano liczby całkowitej, jest {wartosc!r}.")
    return wartosc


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
