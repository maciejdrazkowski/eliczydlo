"""Podział wpłat na należność i odsetki, dług po długu w kolejności listy. Niczego nie zapisuje."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki
from eliczydlo.moduly.ordynacja.dane_podzial import DlugWplat, StanWplat
from eliczydlo.moduly.ordynacja.dane_zaliczenie import StanDlugu, WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu
from eliczydlo.silnik.kontekst import Kontekst


def podziel_wplaty(
    k: Kontekst,
    dlugi: tuple[DlugWplat, ...],
    wplaty: tuple[WplataNaDlug, ...],
    na: date,
    rodzaj: RodzajStawki = RodzajStawki.PODSTAWOWA,
) -> tuple[StanWplat, ...]:
    """Stan każdego długu na dzień `na`. Wpłata, która nie domknęła długu, nie idzie do następnego."""
    pula = _pula(wplaty, na)
    stany: list[StanWplat] = []
    for dlug in dlugi:
        stan, pula = _podziel_dlug(k, dlug, pula, na, rodzaj)
        stany.append(stan)
    return tuple(stany)


def _pula(wplaty: tuple[WplataNaDlug, ...], na: date) -> tuple[WplataNaDlug, ...]:
    # Wpisy po `na` nie są jeszcze w rachunku, więc nie biorą udziału ani w zwrotach, ani w podziale.
    wybrane = sorted((wplata for wplata in wplaty if wplata.dzien <= na), key=lambda wplata: wplata.dzien)
    dodatnie = [wplata for wplata in wybrane if wplata.kwota > 0]
    for zwrot in (wplata for wplata in wybrane if wplata.kwota < 0):
        do_zmniejszenia = -zwrot.kwota
        # Zwrot zmniejsza najpóźniejsze wpłaty z jego dnia albo sprzed niego, więc przeglądamy od końca.
        for numer in reversed(range(len(dodatnie))):
            if do_zmniejszenia == 0:
                break
            wplata = dodatnie[numer]
            if wplata.dzien > zwrot.dzien:
                continue
            ubywa = min(wplata.kwota, do_zmniejszenia)
            dodatnie[numer] = replace(wplata, kwota=wplata.kwota - ubywa)
            do_zmniejszenia -= ubywa
    return tuple(wplata for wplata in dodatnie if wplata.kwota > 0)


def _podziel_dlug(
    k: Kontekst,
    dlug: DlugWplat,
    pula: tuple[WplataNaDlug, ...],
    na: date,
    rodzaj: RodzajStawki,
) -> tuple[StanWplat, tuple[WplataNaDlug, ...]]:
    if dlug.kwota == 0:
        # Dług bez należności nie bierze wpłat, więc cała pula idzie dalej.
        stan = StanDlugu(pozostalo=Decimal(0), odsetki=Decimal(0), zaplacono_odsetek=Decimal(0), obliczenia=())
    elif dlug.bez_odsetek_od_dlugu:
        # Bez odsetek nie ma zwłoki do policzenia, więc każda wpłata zmniejsza tylko należność.
        wplacono = sum((wplata.kwota for wplata in pula), Decimal(0))
        stan = StanDlugu(
            pozostalo=max(Decimal(0), dlug.kwota - wplacono),
            odsetki=Decimal(0),
            zaplacono_odsetek=Decimal(0),
            obliczenia=(),
        )
    else:
        na_dlugu = na if dlug.koniec_odsetek is None else min(na, dlug.koniec_odsetek)
        wplaty_dlugu = tuple(
            WplataNaDlug(
                dzien=wplata.dzien if dlug.koniec_odsetek is None else min(wplata.dzien, dlug.koniec_odsetek),
                kwota=wplata.kwota,
            )
            for wplata in pula
        )
        stan = stan_dlugu(k, dlug.kwota, dlug.termin, wplaty_dlugu, na_dlugu, rodzaj)
    pobrane = dlug.kwota - stan.pozostalo + stan.zaplacono_odsetek
    reszta, domkniecie = _zuzyj(pula, pobrane)
    if stan.pozostalo > 0:
        # Przy otwartej należności żadna wpłata nie przechodzi dalej.
        reszta = ()
    wynik = StanWplat(
        pozostalo=stan.pozostalo,
        odsetki=stan.odsetki,
        zaplacono_odsetek=stan.zaplacono_odsetek,
        obliczenia=stan.obliczenia,
        zalatwiono=domkniecie if stan.pozostalo == 0 else None,
    )
    return wynik, reszta


def _zuzyj(pula: tuple[WplataNaDlug, ...], kwota: Decimal) -> tuple[tuple[WplataNaDlug, ...], date | None]:
    # Zużycie idzie od najwcześniejszej wpłaty. Dzień, w którym kwota się dopełnia, to prawdziwy dzień wpłaty.
    do_zuzycia = kwota
    reszta: list[WplataNaDlug] = []
    domkniecie: date | None = None
    for wplata in pula:
        if do_zuzycia == 0:
            reszta.append(wplata)
        elif wplata.kwota <= do_zuzycia:
            do_zuzycia -= wplata.kwota
            if do_zuzycia == 0:
                domkniecie = wplata.dzien
        else:
            reszta.append(replace(wplata, kwota=wplata.kwota - do_zuzycia))
            do_zuzycia = Decimal(0)
            domkniecie = wplata.dzien
    return tuple(reszta), domkniecie
