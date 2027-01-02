"""Usługa odpadów i BDO: ewidencja odpadów roku, obowiązki BDO, zakończenie działalności i sprawozdanie roczne.

Zapisy idą w transakcji razem z dziennikiem. Odczyty nic nie zapisują.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime

from eliczydlo.moduly.rdzen import baza_odpady as baza
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_odpady import (
    DaneBdo,
    DaneZakonczeniaBdo,
    SprawdzBdo,
    SprawdzZakonczenieBdo,
    WycofajOdpad,
    WynikBdo,
    ZapiszOdpad,
    ZapiszZlozenieBdo,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia, Zlozenie
from eliczydlo.moduly.rdzen.reguly_odpady import OBOWIAZKI_BDO, ZAKONCZENIE_BDO
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

_TABELA = "odpad_roczny"
# Obowiązki i sprawozdanie BDO są od roku 2025, tak jak reguła.
ROK_OBOWIAZKOW_OD = 2025
RODZAJ_SPRAWOZDANIA = "BDO-SPRAWOZDANIE"
KLUCZ_ZOBOWIAZANIA = "rdzen.bdo_sprawozdanie"
_KOD = re.compile(r"[0-9]{2} [0-9]{2} [0-9]{2}")


def zapisz_odpad(k: Kontekst, p: ZapiszOdpad) -> int:
    _sprawdz_odpad(p)
    if baza.czynny_kod(k.conn, p.rok, p.kod):
        raise Odmowa(
            kod="rdzen.odpad_juz_wpisany",
            komunikat="Ten odpad jest już wpisany w tym roku.",
            co_dalej="Wycofaj istniejący wpis i dodaj go ponownie.",
            pole="kod",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.odpad_zapisz")
        odpad_id = baza.dodaj(k.conn, p, k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.odpad_zapisz", _TABELA, odpad_id, None, p)
    return odpad_id


def wycofaj_odpad(k: Kontekst, p: WycofajOdpad) -> None:
    przed = baza.wczytaj_czynny(k.conn, p.id)
    if przed is None:
        # Numer wybiera się z listy czynnych wpisów, więc brak wpisu to błąd programu, nie odmowa dla użytkownika.
        raise KeyError(f"Brak czynnego wpisu odpadu {p.id}.")
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.odpad_wycofaj")
        baza.wycofaj(k.conn, p.id, k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.odpad_wycofaj", _TABELA, p.id, przed, None, powod=p.powod)


def sprawdz_bdo(k: Kontekst, p: SprawdzBdo) -> WynikBdo:
    obliczenie = _obowiazki(k, p.rok, p.transport_cudzych, p.pozwolenie)
    return WynikBdo(
        rok=p.rok,
        wpis_wymagany=_bool(obliczenie, "wpis_wymagany"),
        ewidencja_wytworcy=_bool(obliczenie, "ewidencja_wytworcy"),
        ewidencja_transportu=_bool(obliczenie, "ewidencja_transportu"),
        uproszczona=_uproszczona(obliczenie),
        sprawozdanie=obliczenie.termin("rdzen.termin_sprawozdania_bdo"),
        obliczenie=obliczenie,
    )


def sprawdz_zakonczenie_bdo(k: Kontekst, p: SprawdzZakonczenieBdo) -> Obliczenie:
    return policz(
        ZAKONCZENIE_BDO,
        DaneZakonczeniaBdo(ma_wpis=p.ma_wpis, sklada_sprawozdanie=p.sklada_sprawozdanie),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def zapisz_zlozenie_bdo(k: Kontekst, p: ZapiszZlozenieBdo) -> int:
    wymagaj_dnia(k, p.dzien_zlozenia, "dzien_zlozenia")
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(p.dzien_zlozenia.year, p.dzien_zlozenia.month, p.dzien_zlozenia.day, tzinfo=WARSZAWA)
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=RODZAJ_SPRAWOZDANIA,
            okres=str(p.rok),
            zlozono=zlozono,
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
        ),
    )


def zobowiazania_bdo(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Termin sprawozdania zależy tylko od odpadów roku, bo transport i pozwolenie go nie zmieniają.
    wynik: list[Zobowiazanie] = []
    for rok in baza.lata_z_czynnymi(k.conn, ROK_OBOWIAZKOW_OD):
        obliczenie = _obowiazki(k, rok, transport_cudzych=False, pozwolenie=False)
        termin = obliczenie.termin("rdzen.termin_sprawozdania_bdo")
        if termin is None or not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA,
                nazwa=f"Sprawozdanie BDO za {rok}",
                kwota=None,
                termin=termin,
                encja=_TABELA,
                encja_id=str(rok),
                zalatwiono=_zalatwiono(k, rok),
            )
        )
    return tuple(wynik)


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _obowiazki(k: Kontekst, rok: int, transport_cudzych: bool, pozwolenie: bool) -> Obliczenie:
    dzien = date(rok, 12, 31)
    return policz(
        OBOWIAZKI_BDO,
        DaneBdo(odpady=baza.czynne(k.conn, rok), transport_cudzych=transport_cudzych, pozwolenie=pozwolenie),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _zalatwiono(k: Kontekst, rok: int) -> date | None:
    # Odrzucone złożenie nie załatwia sprawozdania, a liczy się najwcześniejsze z pozostałych.
    zlozone: tuple[Zlozenie, ...] = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_SPRAWOZDANIA, str(rok))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    if not zlozone:
        return None
    pierwsze = min(zlozone, key=lambda z: z.zlozono)
    return pierwsze.zlozono.astimezone(WARSZAWA).date()


def _sprawdz_odpad(p: ZapiszOdpad) -> None:
    if _KOD.fullmatch(p.kod) is None:
        raise Odmowa(
            kod="rdzen.bledny_kod_odpadu",
            komunikat="Kod odpadu ma sześć cyfr w trzech parach, np. 17 01 01.",
            co_dalej="Popraw kod.",
            pole="kod",
        )
    if p.masa_kg <= 0:
        raise Odmowa(
            kod="rdzen.masa_bledna",
            komunikat="Masa musi być większa od zera.",
            co_dalej="Wpisz masę w kilogramach.",
            pole="masa_kg",
        )


def _bool(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def _uproszczona(obliczenie: Obliczenie) -> bool | None:
    # Brak ustalenia znaczy, że przepis nic nie mówi, a nie że ewidencji nie ma.
    if not any(u.klucz == "uproszczona" for u in obliczenie.ustalenia):
        return None
    return _bool(obliczenie, "uproszczona")
