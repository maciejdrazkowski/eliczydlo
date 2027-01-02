"""Usługa historii zdarzeń: strona listy, wpis po nazwach, nieudane kroki od chwili i liczba zdarzeń od chwili."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from eliczydlo.moduly.rdzen import baza_historia
from eliczydlo.moduly.rdzen.baza_historia import RegulaNieudanej, Wiersz, Zawezenie
from eliczydlo.moduly.rdzen.dane_historia import (
    PokazHistorie,
    StatusHistorii,
    StronaHistorii,
    WpisHistorii,
    WynikZdarzenia,
    ZakresHistorii,
)
from eliczydlo.moduly.rdzen.nazwy_historii import nazwa_encji, nazwa_wejscia, opis_operacji
from eliczydlo.moduly.rdzen.opis_wpisu import opis_zmian, zdanie_wpisu, zmiany_pol
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kodek import z_json
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

if TYPE_CHECKING:
    import sqlite3

    from eliczydlo.silnik.kontekst import Kontekst

ROZMIAR_STRONY = 50
# Czas polski decyduje, do którego miesiąca należy wpis. Dziennik zapisuje UTC, więc granice idą na UTC.
WARSZAWA = ZoneInfo("Europe/Warsaw")
KOD_STRONY = "rdzen.historia_strona"
ZDANIE_NIEPEWNEGO = "Program nie zna wyniku. Sprawdź go."
UWAGA_PUSTA = "Nie ma jeszcze zdarzeń."
UWAGA_FILTR = "Żadne zdarzenie nie pasuje do filtrów. W księgach jest ich {wszystkie}."
UWAGA_LICZNIKI = (
    "Wszystkich: {wszystkich}, udanych: {udanych}, nieudanych: {nieudanych}, "
    "do sprawdzenia: {do_sprawdzenia}. Strona {strona} z {stron}."
)

_WYNIKI = {
    "udane": WynikZdarzenia.UDANE,
    "nieudane": WynikZdarzenia.NIEUDANE,
    "do_sprawdzenia": WynikZdarzenia.DO_SPRAWDZENIA,
}
_WYNIKI_FILTRA = {
    StatusHistorii.UDANE: "udane",
    StatusHistorii.NIEUDANE: "nieudane",
    StatusHistorii.DO_SPRAWDZENIA: "do_sprawdzenia",
}


def historia(k: Kontekst, p: PokazHistorie) -> StronaHistorii:
    """Jedna strona historii, od najnowszego zdarzenia. Nic nie zapisuje."""
    reguly = _reguly(k.conn)
    zawezenie = _zawezenie(p)
    liczniki = baza_historia.liczniki(k.conn, replace(zawezenie, wynik=None), reguly)
    wszystkich = sum(liczniki.values())
    razem = wszystkich if zawezenie.wynik is None else liczniki.get(zawezenie.wynik, 0)
    stron = max(1, (razem + ROZMIAR_STRONY - 1) // ROZMIAR_STRONY)
    numer = 1 if p.strona is None else p.strona
    if numer < 1 or numer > stron:
        raise Odmowa(
            kod=KOD_STRONY,
            komunikat="Nie ma takiej strony.",
            co_dalej="Wróć na pierwszą stronę.",
            pole="strona",
        )
    wiersze = baza_historia.wiersze(
        k.conn,
        zawezenie,
        reguly,
        limit=ROZMIAR_STRONY,
        przesuniecie=(numer - 1) * ROZMIAR_STRONY,
    )
    wszystkie_zdarzenia = baza_historia.liczba(k.conn, Zawezenie(), reguly)
    return StronaHistorii(
        wiersze=tuple(_wpis(wiersz) for wiersz in wiersze),
        uwagi=_uwagi(wszystkie_zdarzenia, razem, liczniki, numer, stron),
        strona=numer,
        stron=stron,
        razem=razem,
        wszystkich=wszystkich,
        udanych=liczniki.get("udane", 0),
        nieudanych=liczniki.get("nieudane", 0),
        do_sprawdzenia=liczniki.get("do_sprawdzenia", 0),
    )


def historia_wiersza(k: Kontekst, tabela: str, wiersz_id: int) -> tuple[WpisHistorii, ...]:
    """Wpisy dziennika jednego wiersza od najnowszego, bez stron."""
    wiersze = baza_historia.dziennik_wiersza(k.conn, tabela, wiersz_id, _reguly(k.conn))
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def nieudane_od(k: Kontekst, chwila: datetime) -> tuple[WpisHistorii, ...]:
    """Tylko nieudane zdarzenia od chwili, bez niepewnych. Ujemny limit znaczy brak limitu."""
    wiersze = baza_historia.wiersze(
        k.conn,
        Zawezenie(od=chwila_utc(chwila), wynik="nieudane"),
        _reguly(k.conn),
        limit=-1,
        przesuniecie=0,
    )
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def zdarzen_od(k: Kontekst, chwila: datetime) -> int:
    """Wszystkie zdarzenia obu źródeł od chwili."""
    return baza_historia.liczba(k.conn, Zawezenie(od=chwila_utc(chwila)), _reguly(k.conn))


def _reguly(conn: sqlite3.Connection) -> tuple[RegulaNieudanej, ...]:
    """Reguły nieudaności z nazw operacji. Operacja bez reguły jest udana, więc nieznany zapis nie staje się porażką."""
    reguly: list[RegulaNieudanej] = []
    for operacja in baza_historia.operacje_dziennika(conn):
        nieudana = opis_operacji(operacja).nieudana
        if nieudana == "tak":
            reguly.append(RegulaNieudanej(operacja, None, None))
        elif nieudana.startswith("pole:") and "=" in nieudana:
            pole, _, wartosc = nieudana.removeprefix("pole:").partition("=")
            reguly.append(RegulaNieudanej(operacja, pole, _wartosc_json(wartosc)))
        elif nieudana != "nie":
            raise ValueError(f"Nieznana nieudaność operacji {operacja}: {nieudana}")
    return tuple(reguly)


def _wartosc_json(tekst: str) -> object:
    """Wartość z nazwy pola tak, jak wyglądałaby w JSON: `false` i `true` są logiczne, reszta tekstem."""
    if tekst == "false":
        return False
    if tekst == "true":
        return True
    return tekst


def _zawezenie(p: PokazHistorie) -> Zawezenie:
    zakres = ZakresHistorii.OD_MIESIACA if p.zakres is None else p.zakres
    od: str | None = None
    do: str | None = None
    # Bez miesiąca (wiersz poleceń) lista nie ma granicy czasu, a cała historia pomija miesiąc świadomie.
    if p.miesiac is not None and zakres is not ZakresHistorii.CALA_HISTORIA:
        rok, miesiac = p.miesiac.od.year, p.miesiac.od.month
        od = _poczatek_miesiaca(rok, miesiac)
        if zakres is ZakresHistorii.TEN_MIESIAC:
            do = _poczatek_miesiaca(*_nastepny(rok, miesiac))
    return Zawezenie(
        od=od,
        do=do,
        encja=p.encja or None,
        operacja=p.operacja or None,
        wejscie=p.wejscie or None,
        wynik=None if p.status is None else _WYNIKI_FILTRA[p.status],
    )


def _poczatek_miesiaca(rok: int, miesiac: int) -> str:
    """Pierwsza chwila miesiąca czasu polskiego jako znacznik UTC, taki jak w dzienniku."""
    return chwila_utc(datetime(rok, miesiac, 1, tzinfo=WARSZAWA))


def _nastepny(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def _uwagi(
    wszystkie_zdarzenia: int,
    razem: int,
    liczniki: dict[str, int],
    numer: int,
    stron: int,
) -> tuple[str, ...]:
    if wszystkie_zdarzenia == 0:
        return (UWAGA_PUSTA,)
    if razem == 0:
        return (UWAGA_FILTR.format(wszystkie=wszystkie_zdarzenia),)
    return (
        UWAGA_LICZNIKI.format(
            wszystkich=sum(liczniki.values()),
            udanych=liczniki.get("udane", 0),
            nieudanych=liczniki.get("nieudane", 0),
            do_sprawdzenia=liczniki.get("do_sprawdzenia", 0),
            strona=numer,
            stron=stron,
        ),
    )


def _wpis(wiersz: Wiersz) -> WpisHistorii:
    (wpis_id, czas, operacja, encja, wiersz_id, wejscie, osoba, powod, id_polecenia, przed, po, odmowa_json, stan, wynik) = (
        wiersz
    )
    nazwa = opis_operacji(operacja).nazwa
    dziennik = stan is None
    if stan == "niepewne":
        zdanie = ZDANIE_NIEPEWNEGO
    elif dziennik:
        zdanie = zdanie_wpisu(nazwa, nazwa_encji(encja), wiersz_id, przed, po)
    else:
        zdanie = nazwa
    zmiany = zmiany_pol(operacja, przed, po) if dziennik else ()
    return WpisHistorii(
        id=wpis_id,
        czas=_czas(czas),
        nazwa=nazwa,
        zdanie=zdanie,
        encja=encja,
        wiersz_id=wiersz_id,
        wynik=_WYNIKI[wynik],
        adres=f"/wykonania/{id_polecenia}" if stan == "niepewne" else "",
        wejscie=nazwa_wejscia(wejscie),
        osoba=osoba,
        powod=powod,
        id_polecenia=id_polecenia,
        zmiany=zmiany,
        opis_zmian=opis_zmian(zmiany),
        przed=przed or "",
        po=po or "",
        odmowa="" if odmowa_json is None else z_json(OpisOdmowy, odmowa_json).komunikat,
    )


def _czas(tekst: str) -> datetime:
    """Czas z dziennika w UTC, pokazany w czasie polskim."""
    return datetime.strptime(tekst, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC).astimezone(WARSZAWA)
