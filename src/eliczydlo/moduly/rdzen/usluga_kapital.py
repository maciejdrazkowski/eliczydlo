"""Usługa kapitału zakładowego i kontroli wypłat wspólnikom: kapitał na dzień, stan początkowy i sprawdzenie wypłaty.

Zapisy idą w transakcji razem z dziennikiem. Odczyty nic nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_kapital as baza
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_kapital import (
    DaneWyplaty,
    PodgladKapitalu,
    SprawdzWyplate,
    WycofajKapitalPoczatkowy,
    ZapisanyKapital,
    ZapiszKapitalPoczatkowy,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, RodzajZdarzenia, Zdarzenie
from eliczydlo.moduly.rdzen.reguly_kapital import W_WYPLATA_WSPOLNIKOWI
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia, wymagaj_kwoty
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_kapitalu",
    "rdzen.kapital_zero",
    "rdzen.kapital_poczatkowy_nie_ma",
)

_ZAPIS = "rdzen.kapital_poczatkowy_zapisz"
_WYCOFANIE = "rdzen.kapital_poczatkowy_wycofaj"


@dataclass(frozen=True, slots=True)
class _Punkt:
    """Miejsce, od którego liczy się kapitał: dzień i kapitał na ten dzień w groszach."""

    dzien: date
    kapital_gr: int


def kapital_zakladowy(k: Kontekst, dzien: date) -> Decimal:
    """Kapitał zakładowy na dzień: punkt wyjścia plus zmiany wpisane po nim, nie później niż ten dzień."""
    punkt = _punkt(k, dzien)
    return z_groszy(punkt.kapital_gr + baza.suma_zmian(k.conn, punkt.dzien, dzien))


def umorzone_z_zysku(k: Kontekst, dzien: date) -> Decimal:
    """Nominał udziałów umorzonych z czystego zysku, wpisany po punkcie wyjścia i nie później niż dzień."""
    punkt = _punkt(k, dzien)
    return z_groszy(baza.suma_umorzen_z_zysku(k.conn, punkt.dzien, dzien))


def umowa_z_wzorca(k: Kontekst) -> bool:
    # Czynna umowa jest jedna, a ostatnia na liście jest najnowsza, bo zdarzenia idą rosnąco po dacie.
    umowy = _umowy_spolki(k)
    return bool(umowy) and umowy[-1].forma is FormaUmowy.S24


def sprawdz_wyplate(k: Kontekst, p: SprawdzWyplate) -> Obliczenie:
    # Nic nie zapisuje. Wołający sprawdza wypłatę przed zapisem.
    kapital = kapital_zakladowy(k, p.dzien)
    return policz(
        W_WYPLATA_WSPOLNIKOWI,
        DaneWyplaty(tytul=p.tytul, kwota=p.kwota, aktywa_netto=p.aktywa_netto, kapital_zakladowy=kapital),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def podglad_zapisz_kapital_poczatkowy(k: Kontekst, p: ZapiszKapitalPoczatkowy) -> PodgladKapitalu:
    _sprawdz_zapis(k, p)
    return PodgladKapitalu(
        skutki=(f"Kapitał zakładowy od {p.dzien:%d.%m.%Y} wyniesie {kwota_tekst(p.kapital)} zł.",),
    )


def zapisz_kapital_poczatkowy(k: Kontekst, p: ZapiszKapitalPoczatkowy) -> ZapisanyKapital:
    _sprawdz_zapis(k, p)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _ZAPIS)
        wpis_id = baza.wstaw_stan(k.conn, k.zegar.teraz(), p.dzien, p.kapital)
        dziennik.zapisz(k, _ZAPIS, baza.TABELA, wpis_id, None, p)
    return ZapisanyKapital(id=wpis_id, dzien=p.dzien, kapital=p.kapital)


def podglad_wycofaj_kapital_poczatkowy(k: Kontekst, p: WycofajKapitalPoczatkowy) -> PodgladKapitalu:
    stan = _czynny_stan(k, p.id)
    return PodgladKapitalu(skutki=(f"Kapitał od {stan.dzien:%d.%m.%Y} przestanie się liczyć.",))


def wycofaj_kapital_poczatkowy(k: Kontekst, p: WycofajKapitalPoczatkowy) -> None:
    przed = _czynny_stan(k, p.id)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _WYCOFANIE)
        baza.wycofaj_stan(k.conn, k.zegar.teraz(), p.id, p.powod)
        dziennik.zapisz(k, _WYCOFANIE, baza.TABELA, p.id, przed, None, powod=p.powod)


def _punkt(k: Kontekst, dzien: date) -> _Punkt:
    umowy = tuple(z for z in _umowy_spolki(k) if z.data <= dzien)
    stan = baza.ostatni_stan(k.conn, dzien)
    ostatnia = umowy[-1] if umowy else None
    # Przy tym samym dniu wygrywa stan początkowy, bo jest zapisem wprost z kapitałem na ten dzień.
    if stan is not None and (ostatnia is None or stan.dzien >= ostatnia.data):
        return _Punkt(dzien=stan.dzien, kapital_gr=stan.kapital_gr)
    if ostatnia is not None and ostatnia.kapital is not None:
        return _Punkt(dzien=ostatnia.data, kapital_gr=na_grosze(ostatnia.kapital))
    raise Odmowa(
        "rdzen.brak_kapitalu",
        "Nie ma zapisanego kapitału zakładowego.",
        "Zapisz umowę spółki albo kapitał z KRS.",
    )


def _umowy_spolki(k: Kontekst) -> tuple[Zdarzenie, ...]:
    # Umowa bez kapitału nie nadaje się na punkt wyjścia, więc pomijamy ją tutaj.
    return tuple(
        z
        for z in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI)
        if z.kapital is not None
    )


def _sprawdz_zapis(k: Kontekst, p: ZapiszKapitalPoczatkowy) -> None:
    if p.kapital <= 0:
        raise Odmowa(
            "rdzen.kapital_zero",
            "Kapitał musi być większy od zera.",
            "Wpisz kapitał z KRS.",
            pole="kapital",
        )
    wymagaj_kwoty(p.kapital, "kapital")
    wymagaj_dnia(k, p.dzien, "dzien")


def _czynny_stan(k: Kontekst, wpis_id: int) -> baza.StanPoczatkowy:
    stan = baza.czynny_stan(k.conn, wpis_id)
    if stan is None:
        raise Odmowa(
            "rdzen.kapital_poczatkowy_nie_ma",
            "Nie ma czynnego wpisu kapitału początkowego o tym numerze.",
            "Wybierz wpis z listy.",
            pole="id",
        )
    return stan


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
