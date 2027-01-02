"""Przeliczenie kwot z walut na złote i moment WDT: kurs z bazy rdzenia albo podany ręcznie, bez sieci."""

from __future__ import annotations

from datetime import date, timedelta
from typing import assert_never

from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.vat.dane_przeliczenie import DanePrzeliczenia, DaneWdt, PrzeliczKwote, Przeliczenie, ZrodloKursu
from eliczydlo.moduly.vat.reguly_przeliczenie import WYBOR_MOMENT_WDT, WYBOR_PRZELICZENIE_WALUTY
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

# Dni zamknięcia systemu TARGET, w których EBC nie ogłasza kursu. Kalendarz jest stałą techniczną spoza ELI.
_STALE_DNI_TARGET = frozenset({(1, 1), (5, 1), (12, 25), (12, 26)})


def _wielkanoc(rok: int) -> date:
    # Anonimowy algorytm gregoriański: reszty z cyklu księżycowego, słonecznego i dnia tygodnia wyznaczają niedzielę.
    a = rok % 19
    b, c = divmod(rok, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    p = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * p) // 451
    miesiac, dzien = divmod(h + p - 7 * m + 114, 31)
    return date(rok, miesiac, dzien + 1)


def _zamkniety_target(dzien: date) -> bool:
    if (dzien.month, dzien.day) in _STALE_DNI_TARGET:
        return True
    # Wielki Piątek i Poniedziałek Wielkanocny są dniami zamknięcia, a zmieniają się z rokiem.
    wielkanoc = _wielkanoc(dzien.year)
    return dzien in (wielkanoc - timedelta(days=2), wielkanoc + timedelta(days=1))


def ostatni_dzien_ebc(dzien: date) -> date:
    """Ostatni dzień od poniedziałku do piątku przed `dzien`, w którym EBC ogłasza kurs."""
    kandydat = dzien - timedelta(days=1)
    while kandydat.weekday() >= 5 or _zamkniety_target(kandydat):
        kandydat -= timedelta(days=1)
    return kandydat


def przelicz(k: Kontekst, p: PrzeliczKwote) -> Przeliczenie:
    cechy = k.firma.na_dzien(p.dzien_odniesienia)
    match p.zrodlo:
        case ZrodloKursu.NBP:
            # Rdzeń szuka kursu tylko z dokładnie wskazanego dnia, więc bierze dzień z terminu.
            # Dzień poprzedni nie wystarcza: w poniedziałek to niedziela bez tabeli NBP.
            dzien_nbp = k.przepisy.termin("vat.kurs_nbp_dzien", p.dzien_odniesienia).dzien
            nbp = rdzen_usluga.kurs_nbp(k, p.waluta, dzien_nbp)
            dane = DanePrzeliczenia(
                kwota=p.kwota,
                waluta=p.waluta,
                zrodlo=p.zrodlo,
                kurs=nbp.kurs,
                dzien_kursu=nbp.data,
                dzien_odniesienia=p.dzien_odniesienia,
                ostatni_dzien_ebc=None,
                przeznaczenie=p.przeznaczenie,
            )
            obliczenie = _policz(k, dane, cechy, p.dzien_odniesienia)
            return Przeliczenie(
                kwota_zl=obliczenie.kwota("kwota_zl").wartosc,
                kurs=nbp.kurs,
                dzien_kursu=nbp.data,
                tabela=nbp.tabela,
                obliczenie=obliczenie,
            )
        case ZrodloKursu.EBC:
            # Brak kursu albo dnia przekazuje się dalej jako `None`, a odmawia reguła z polem, którego brakuje.
            dane = DanePrzeliczenia(
                kwota=p.kwota,
                waluta=p.waluta,
                zrodlo=p.zrodlo,
                kurs=p.kurs_ebc,
                dzien_kursu=p.dzien_kursu_ebc,
                dzien_odniesienia=p.dzien_odniesienia,
                ostatni_dzien_ebc=ostatni_dzien_ebc(p.dzien_odniesienia),
                przeznaczenie=p.przeznaczenie,
            )
            try:
                obliczenie = _policz(k, dane, cechy, p.dzien_odniesienia)
            except Odmowa as odmowa:
                raise _w_formularzu(odmowa) from None
            dzien_kursu = obliczenie.ustalenie("dzien_kursu").wartosc
            if not isinstance(dzien_kursu, date):
                raise ValueError("Kurs EBC bez dnia kursu to błąd programu.")
            return Przeliczenie(
                kwota_zl=obliczenie.kwota("kwota_zl").wartosc,
                kurs=obliczenie.kwota("kurs").wartosc,
                dzien_kursu=dzien_kursu,
                tabela=None,
                obliczenie=obliczenie,
            )
        case _:
            assert_never(p.zrodlo)


# Reguła nazywa pola danych, a formularz operacji nazywa pola kursu EBC z przedrostkiem.
_POLA_FORMULARZA_EBC = {"kurs": "kurs_ebc", "dzien_kursu": "dzien_kursu_ebc"}


def _w_formularzu(odmowa: Odmowa) -> Odmowa:
    if odmowa.pole is None:
        return odmowa
    return odmowa.z_polem(_POLA_FORMULARZA_EBC.get(odmowa.pole, odmowa.pole))


def _policz(k: Kontekst, dane: DanePrzeliczenia, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(WYBOR_PRZELICZENIE_WALUTY, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)


def moment_wdt(k: Kontekst, d: DaneWdt) -> Obliczenie:
    return policz(WYBOR_MOMENT_WDT, d, cechy=k.firma.na_dzien(d.dostawa), na_dzien=d.dostawa, przepisy=k.przepisy)
