"""Usługa zapisów rdzenia: oświadczenia, kwoty wpisane, wpłaty, ustawienia i cofanie wpisów.

Każdy zapis otwiera transakcję, sprawdza dane, zapisuje przez `silnik.baza` i dopisuje wpis
do dziennika w tej samej transakcji. Odczyty nic nie zapisują. Kwoty są w `Decimal`, a do bazy
idą w groszach. Ułamek grosza to odmowa, bo nic go nie zaokrągla.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import (
    RODZAJE_WPLAT,
    CofnietyWpis,
    CofnijWpis,
    KwotaWpisana,
    ListaWpisow,
    NowaWplata,
    Oswiadczenie,
    PodgladCofniecia,
    PokazWpisy,
    RodzajZapisu,
    TabelaWpisu,
    Wplata,
    Wpis,
    Ustawienie,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.pusta_wartosc",
    "rdzen.kwota_grosze",
    "rdzen.kwota_zero",
    "rdzen.wplata_rodzaj",
    "rdzen.wplata_z_przyszlosci",
    "rdzen.powod_pusty",
    "rdzen.wpisu_nie_ma",
    "rdzen.oswiadczenie_niejednoznaczne",
)

# Wyzwalacz bazy podaje kod i komunikat, bez kroku dalej. Krok dla jego kodów bierze się stąd.
_DALEJ_Z_BAZY: dict[str, str] = {
    "baza.jest_czynny": "Cofnij wpis na liście wpisów.",
}

# Wpłata składana: `pcc:<czynność>` albo `podatek_lokalny:<id>:<nr>`, liczby dodatnie.
_WZOR_SKLADANY = re.compile(r"pcc:[1-9][0-9]*|podatek_lokalny:[1-9][0-9]*:[1-9][0-9]*")
_BEZ_TRAFIEN = "Żaden wpis nie pasuje do filtra."


def zapisz_oswiadczenie(
    k: Kontekst,
    rodzaj: str,
    kod: str,
    okres: Okres,
    wartosc: str,
    data_oswiadczenia: date | None,
    osoba_id: int | None = None,
) -> int:
    if not wartosc.strip():
        raise Odmowa(
            kod="rdzen.pusta_wartosc",
            komunikat="Wpisz wartość.",
            co_dalej="Uzupełnij pole.",
            pole="wartosc",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zapisz_oswiadczenie")
        oswiadczenie_id = baza_zapisy.wstaw_oswiadczenie(
            k.conn, k.zegar.teraz(), rodzaj, kod, okres, wartosc, data_oswiadczenia, osoba_id
        )
        dziennik.zapisz(
            k,
            "rdzen.zapisz_oswiadczenie",
            "oswiadczenie",
            oswiadczenie_id,
            None,
            Oswiadczenie(oswiadczenie_id, rodzaj, kod, okres.od, okres.do, osoba_id, wartosc, data_oswiadczenia),
        )
    return oswiadczenie_id


def oswiadczenie(
    k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None = None
) -> Oswiadczenie | None:
    for wpis in baza_zapisy.oswiadczenia_czynne(k.conn):
        if (
            wpis.rodzaj == rodzaj
            and wpis.kod == kod
            and wpis.od == okres.od
            and wpis.do == okres.do
            and wpis.osoba_id == osoba_id
        ):
            return wpis
    return None


def oswiadczenia(k: Kontekst, rodzaj: str, okres: Okres) -> tuple[Oswiadczenie, ...]:
    return tuple(
        wpis
        for wpis in baza_zapisy.oswiadczenia_czynne(k.conn)
        if wpis.rodzaj == rodzaj and _zachodzi(wpis.od, wpis.do, okres)
    )


def oswiadczenie_na_dzien(k: Kontekst, rodzaj: str, osoba_id: int | None, dzien: date) -> str | None:
    pasujace = [
        wpis
        for wpis in baza_zapisy.oswiadczenia_czynne(k.conn)
        if wpis.rodzaj == rodzaj
        and wpis.osoba_id == osoba_id
        and wpis.od <= dzien
        and (wpis.do is None or wpis.do >= dzien)
    ]
    if not pasujace:
        return None
    if len(pasujace) > 1:
        raise Odmowa(
            kod="rdzen.oswiadczenie_niejednoznaczne",
            komunikat="Na ten dzień są dwa różne oświadczenia.",
            co_dalej="Cofnij jedno z nich.",
        )
    return pasujace[0].wartosc


def cofnij_oswiadczenie(k: Kontekst, oswiadczenie_id: int, powod: str) -> None:
    _sprawdz_powod(powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.cofnij_oswiadczenie")
        wpis = _wpis_czynny(k, TabelaWpisu.OSWIADCZENIE, oswiadczenie_id)
        if wpis is None:
            raise Odmowa(
                kod="rdzen.wpisu_nie_ma",
                komunikat="Nie ma czynnego wpisu o tym numerze.",
                co_dalej="Wybierz wpis z listy.",
                pole="wpis_id",
            )
        cofniecie_id = baza_zapisy.cofnij_wiersz(k.conn, "oswiadczenie", oswiadczenie_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.cofnij_oswiadczenie", "oswiadczenie", cofniecie_id, wpis, None, powod=powod)


def wpisz_kwote(
    k: Kontekst,
    rodzaj: str,
    kod: str,
    okres: Okres,
    kwota: Decimal,
    zrodlo: str,
    osoba_id: int | None = None,
) -> int:
    kwota_gr = _grosze(kwota)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.wpisz_kwote")
        kwota_id = baza_zapisy.wstaw_kwote(k.conn, k.zegar.teraz(), rodzaj, kod, okres, kwota_gr, zrodlo, osoba_id)
        dziennik.zapisz(
            k,
            "rdzen.wpisz_kwote",
            "kwota_wpisana",
            kwota_id,
            None,
            KwotaWpisana(kwota_id, kod, okres, osoba_id, kwota, zrodlo),
        )
    return kwota_id


def kwota_wpisana(
    k: Kontekst, rodzaj: str, kod: str, okres: Okres, osoba_id: int | None = None
) -> Decimal | None:
    for wpis_rodzaj, kwota in baza_zapisy.kwoty_czynne(k.conn):
        if (
            wpis_rodzaj == rodzaj
            and kwota.kod == kod
            and kwota.okres == okres
            and kwota.osoba_id == osoba_id
        ):
            return kwota.kwota
    return None


def kwoty_wpisane(
    k: Kontekst, rodzaj: str, okres: Okres, osoba_id: int | None = None
) -> tuple[KwotaWpisana, ...]:
    return tuple(
        kwota
        for wpis_rodzaj, kwota in baza_zapisy.kwoty_czynne(k.conn)
        if wpis_rodzaj == rodzaj and kwota.osoba_id == osoba_id and _zachodzi(kwota.okres.od, kwota.okres.do, okres)
    )


def cofnij_kwote(k: Kontekst, wiersz_id: int, powod: str) -> None:
    _sprawdz_powod(powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.cofnij_kwote")
        wpis = _wpis_czynny(k, TabelaWpisu.KWOTA_WPISANA, wiersz_id)
        if wpis is None:
            raise Odmowa(
                kod="rdzen.wpisu_nie_ma",
                komunikat="Nie ma czynnego wpisu o tym numerze.",
                co_dalej="Wybierz wpis z listy.",
                pole="wpis_id",
            )
        cofniecie_id = baza_zapisy.cofnij_wiersz(k.conn, "kwota_wpisana", wiersz_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.cofnij_kwote", "kwota_wpisana", cofniecie_id, wpis, None, powod=powod)


def zapisz_wplate(k: Kontekst, w: NowaWplata) -> int:
    if w.rodzaj not in RODZAJE_WPLAT and _WZOR_SKLADANY.fullmatch(w.rodzaj) is None:
        raise Odmowa(
            kod="rdzen.wplata_rodzaj",
            komunikat="Program nie zna tego rodzaju wpłaty.",
            co_dalej="Wybierz rodzaj z listy.",
            pole="rodzaj",
        )
    if w.kwota <= 0:
        raise Odmowa(
            kod="rdzen.kwota_zero",
            komunikat="Kwota wpłaty musi być większa od zera.",
            co_dalej="Popraw kwotę.",
            pole="kwota",
        )
    grosze = _grosze(w.kwota)
    if w.data > k.zegar.dzis():
        raise Odmowa(
            kod="rdzen.wplata_z_przyszlosci",
            komunikat="Ta data jest z przyszłości.",
            co_dalej="Wpisz dzień zapłaty.",
            pole="data",
        )
    kwota_gr = -grosze if w.zwrot else grosze
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zapisz_wplate")
        wplata_id = baza_zapisy.wstaw_wplate(
            k.conn, k.zegar.teraz(), w.rodzaj, w.data, w.okres, kwota_gr, w.uwagi, w.dokument_id, w.osoba_id
        )
        dziennik.zapisz(
            k,
            "rdzen.zapisz_wplate",
            "wplata",
            wplata_id,
            None,
            Wplata(
                id=wplata_id,
                rodzaj=w.rodzaj,
                data=w.data,
                okres=w.okres,
                kwota=-w.kwota if w.zwrot else w.kwota,
                uwagi=w.uwagi,
                dokument_id=w.dokument_id,
                osoba_id=w.osoba_id,
                rodzaj_zapisu=RodzajZapisu.PIERWOTNY,
                koryguje_id=None,
            ),
        )
    return wplata_id


def wplaty(k: Kontekst, rodzaj: str, rok: int, osoba_id: int | None = None) -> tuple[Wplata, ...]:
    return tuple(
        wplata
        for wplata in baza_zapisy.wplaty_wiersze(k.conn)
        if wplata.rodzaj == rodzaj and wplata.okres[:4] == f"{rok:04d}" and wplata.osoba_id == osoba_id
    )


def wplata(k: Kontekst, wplata_id: int) -> Wplata | None:
    wiersz = baza_zapisy.wplata_wiersz(k.conn, wplata_id)
    if wiersz is None:
        return None
    stornujace = {s.koryguje_id for s in baza_zapisy.wplaty_wiersze(k.conn) if s.rodzaj_zapisu is RodzajZapisu.STORNO}
    return None if wplata_id in stornujace else wiersz


def cofnij_wplate(k: Kontekst, wplata_id: int, powod: str) -> int:
    _sprawdz_powod(powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.cofnij_wplate")
        oryginal = baza_zapisy.wplata_wiersz(k.conn, wplata_id)
        if oryginal is None:
            raise Odmowa(
                kod="rdzen.wpisu_nie_ma",
                komunikat="Nie ma czynnego wpisu o tym numerze.",
                co_dalej="Wybierz wpis z listy.",
                pole="wpis_id",
            )
        storno_id = baza_zapisy.stornuj_wplate(k.conn, k.zegar.teraz(), wplata_id, powod)
        dziennik.zapisz(k, "rdzen.cofnij_wplate", "wplata", storno_id, oryginal, None, powod=powod)
    return storno_id


def zmien_ustawienie(k: Kontekst, klucz: str, wartosc: str, od: date) -> int:
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zmien_ustawienie")
        wiersz_id = baza_zapisy.zmien_ustawienie(k.conn, k.zegar.teraz(), klucz, wartosc, od)
        dziennik.zapisz(
            k,
            "rdzen.zmien_ustawienie",
            "ustawienie",
            wiersz_id,
            None,
            Ustawienie(klucz, wartosc, od, None),
        )
    return wiersz_id


def ustawienie_na(k: Kontekst, klucz: str, dzien: date) -> str | None:
    return baza_zapisy.wartosc_ustawienia(k.conn, klucz, dzien)


def zakoncz_ustawienie(k: Kontekst, klucz: str, dzien: date) -> None:
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zakoncz_ustawienie")
        wiersz_id, wartosc, od = baza_zapisy.zakoncz_ustawienie(k.conn, klucz, dzien)
        dziennik.zapisz(
            k,
            "rdzen.zakoncz_ustawienie",
            "ustawienie",
            wiersz_id,
            None,
            Ustawienie(klucz, wartosc, od, dzien),
        )


def wpisy(k: Kontekst, polecenie: PokazWpisy) -> ListaWpisow:
    """Czynne wpisy tabeli zachodzące na okres. Pusty filtr przy niepustej tabeli daje uwagę."""
    wszystkie = _wpisy_czynne(k, polecenie.tabela)
    wybrane = tuple(
        sorted(
            (wpis for wpis in wszystkie if _zachodzi(wpis.od, wpis.do, polecenie.okres)),
            key=lambda wpis: (wpis.od, wpis.id),
        )
    )
    uwagi = (_BEZ_TRAFIEN,) if wszystkie and not wybrane else ()
    return ListaWpisow(wiersze=wybrane, uwagi=uwagi)


def podglad_cofniecia_wpisu(k: Kontekst, polecenie: CofnijWpis) -> PodgladCofniecia:
    wpis = _sprawdz_cofniecie(k, polecenie)
    return PodgladCofniecia(
        skutki=_skutki(polecenie.tabela),
        rodzaj=wpis.rodzaj,
        okres=_okres_tekst(polecenie.tabela, wpis),
        wartosc=wpis.wartosc,
    )


def cofnij_wpis(k: Kontekst, polecenie: CofnijWpis) -> CofnietyWpis:
    _sprawdz_cofniecie(k, polecenie)
    match polecenie.tabela:
        case TabelaWpisu.OSWIADCZENIE:
            cofnij_oswiadczenie(k, polecenie.wpis_id, polecenie.powod)
        case TabelaWpisu.KWOTA_WPISANA:
            cofnij_kwote(k, polecenie.wpis_id, polecenie.powod)
        case TabelaWpisu.WPLATA:
            cofnij_wplate(k, polecenie.wpis_id, polecenie.powod)
        case _ as nieznana:
            assert_never(nieznana)
    return CofnietyWpis(id=polecenie.wpis_id)


def _wpisy_czynne(k: Kontekst, tabela: TabelaWpisu) -> tuple[Wpis, ...]:
    match tabela:
        case TabelaWpisu.OSWIADCZENIE:
            return tuple(
                Wpis(o.id, o.rodzaj, o.kod, o.od, o.do, o.osoba_id, o.wartosc, tabela)
                for o in baza_zapisy.oswiadczenia_czynne(k.conn)
            )
        case TabelaWpisu.KWOTA_WPISANA:
            return tuple(
                Wpis(
                    kwota.id, rodzaj, kwota.kod, kwota.okres.od, kwota.okres.do, kwota.osoba_id, kwota_tekst(kwota.kwota), tabela
                )
                for rodzaj, kwota in baza_zapisy.kwoty_czynne(k.conn)
            )
        case TabelaWpisu.WPLATA:
            wiersze = baza_zapisy.wplaty_wiersze(k.conn)
            stornowane = {s.koryguje_id for s in wiersze if s.rodzaj_zapisu is RodzajZapisu.STORNO}
            return tuple(
                Wpis(w.id, w.rodzaj, w.okres, w.data, w.data, w.osoba_id, kwota_tekst(w.kwota), tabela)
                for w in wiersze
                if w.rodzaj_zapisu is not RodzajZapisu.STORNO and w.id not in stornowane
            )
        case _ as nieznana:
            assert_never(nieznana)


def _wpis_czynny(k: Kontekst, tabela: TabelaWpisu, wpis_id: int) -> Wpis | None:
    return next((wpis for wpis in _wpisy_czynne(k, tabela) if wpis.id == wpis_id), None)


def _sprawdz_cofniecie(k: Kontekst, polecenie: CofnijWpis) -> Wpis:
    _sprawdz_powod(polecenie.powod)
    wpis = _wpis_czynny(k, polecenie.tabela, polecenie.wpis_id)
    if wpis is None:
        raise Odmowa(
            kod="rdzen.wpisu_nie_ma",
            komunikat="Nie ma czynnego wpisu o tym numerze.",
            co_dalej="Wybierz wpis z listy.",
            pole="wpis_id",
        )
    return wpis


def _skutki(tabela: TabelaWpisu) -> tuple[str, ...]:
    match tabela:
        case TabelaWpisu.OSWIADCZENIE | TabelaWpisu.KWOTA_WPISANA:
            return ("Wpis zostanie cofnięty, a jego zapis zostaje w dzienniku.",)
        case TabelaWpisu.WPLATA:
            return ("Wpłata zostanie wystornowana, a jej zapis zostaje w dzienniku.",)
        case _ as nieznana:
            assert_never(nieznana)


def _okres_tekst(tabela: TabelaWpisu, wpis: Wpis) -> str:
    # Wpłata ma okres miesiąca, na który płacono, a data zapłaty jest tylko dniem wpisu.
    if tabela is TabelaWpisu.WPLATA:
        return wpis.kod
    if wpis.do is None or wpis.do == wpis.od:
        return f"{wpis.od:%d.%m.%Y}"
    return f"{wpis.od:%d.%m.%Y} do {wpis.do:%d.%m.%Y}"


def _zachodzi(od: date, do: date | None, okres: Okres) -> bool:
    return od <= okres.do and (do is None or do >= okres.od)


def _grosze(kwota: Decimal) -> int:
    # Ułamek grosza odrzucamy zamiast zaokrąglać, bo zaokrąglenie zmieniłoby kwotę po cichu.
    if kwota.scaleb(2) != kwota.scaleb(2).to_integral_value():
        raise Odmowa(
            kod="rdzen.kwota_grosze",
            komunikat="Kwota ma ułamek grosza.",
            co_dalej="Podaj najwyżej dwa miejsca po przecinku.",
            pole="kwota",
        )
    return na_grosze(kwota)


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa(
            kod="rdzen.powod_pusty",
            komunikat="Wpisz powód cofnięcia.",
            co_dalej="Uzupełnij pole.",
            pole="powod",
        )


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa` z dalszym krokiem z tabeli."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        dalej = _DALEJ_Z_BAZY.get(odmowa.kod, odmowa.co_dalej)
        raise replace(odmowa, co_dalej=dalej) from blad
