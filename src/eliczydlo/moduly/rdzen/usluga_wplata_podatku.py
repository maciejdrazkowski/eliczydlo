"""Usługa wpłat podatków: okres wpłaty, wspólnik i zgodność rodzaju z formą firmy.

Sprawdza dane przed zapisem, a sam zapis idzie przez `usluga_zapisy.zapisz_wplate`. Dzięki temu wpłata nie trafia
do bazy bez wspólnika tam, gdzie wspólnik płaci, ani z rodzajem, którego forma nie płaci.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_wplata_podatku import PodatekWplaty, ZapisanaWplata, ZapiszWplatePodatku
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty, TabelaWpisu
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.wplata_przed_rokiem",
    "rdzen.wplata_brak_wspolnika",
    "rdzen.wplata_wspolnik_zbedny",
    "rdzen.wplata_nie_dla_spolki",
)

# Od dochodu wspólnika spółki cywilnej płaci wspólnik. Pozostałe podatki spółki cywilnej płaci spółka.
_NA_WSPOLNIKA: frozenset[PodatekWplaty] = frozenset(
    {
        PodatekWplaty.PIT_ZALICZKA,
        PodatekWplaty.PIT_ROCZNY,
        PodatekWplaty.RYCZALT,
        PodatekWplaty.RYCZALT_ROCZNY,
        PodatekWplaty.PIT_DANINA,
        PodatekWplaty.PIT_ZALICZKA_ODSETKI,
    }
)
# Spółka z o.o. płaci za siebie tylko podatki, które nie są podatkiem od dochodu osób fizycznych.
_SPOLKA_ZOO: frozenset[PodatekWplaty] = frozenset(
    {PodatekWplaty.VAT, PodatekWplaty.PIT4, PodatekWplaty.PIT8AR, PodatekWplaty.SRODOWISKO}
)
# Te podatki płaci się raz w roku, więc okres wpłaty to grudzień roku z okresu, a nie jego ostatni miesiąc.
# Opłatę za środowisko wnosi się raz za cały rok kalendarzowy, więc okres to grudzień tego roku.
_ROCZNE: frozenset[PodatekWplaty] = frozenset(
    {PodatekWplaty.PIT_ROCZNY, PodatekWplaty.RYCZALT_ROCZNY, PodatekWplaty.PIT_DANINA, PodatekWplaty.SRODOWISKO}
)


def zapisz_wplate_podatku(k: Kontekst, p: ZapiszWplatePodatku) -> ZapisanaWplata:
    rodzaj = _rodzaj_wplaty(p.rodzaj)
    # Zapłata sprzed roku rozliczenia to zwykle pomyłka w dacie, więc program ją odrzuca zanim cokolwiek zapisze.
    if p.data < date(p.okres.do.year, 1, 1):
        raise Odmowa(
            kod="rdzen.wplata_przed_rokiem",
            komunikat="Zapłata jest wcześniejsza niż rok, którego dotyczy.",
            co_dalej="Sprawdź rok w dacie.",
            pole="data",
        )
    okres = _okres_wplaty(p.rodzaj, p.okres)
    osoba_id = _osoba_platnika(k, p)
    with transakcja(k.conn):
        wplata_id = usluga_zapisy.zapisz_wplate(
            k,
            NowaWplata(
                rodzaj=rodzaj,
                data=p.data,
                okres=okres,
                kwota=p.kwota,
                zwrot=p.zwrot,
                uwagi=p.uwagi,
                osoba_id=osoba_id,
            ),
        )
    return ZapisanaWplata(
        id=wplata_id,
        tabela=TabelaWpisu.WPLATA,
        rodzaj=p.rodzaj,
        okres=okres,
        kwota=-p.kwota if p.zwrot else p.kwota,
    )


def _rodzaj_wplaty(rodzaj: PodatekWplaty) -> RodzajWplaty:
    match rodzaj:
        case PodatekWplaty.PIT_ZALICZKA:
            return RodzajWplaty.PIT_ZALICZKA
        case PodatekWplaty.PIT_ROCZNY:
            return RodzajWplaty.PIT_ROCZNY
        case PodatekWplaty.RYCZALT:
            return RodzajWplaty.RYCZALT
        case PodatekWplaty.RYCZALT_ROCZNY:
            return RodzajWplaty.RYCZALT_ROCZNY
        case PodatekWplaty.VAT:
            return RodzajWplaty.VAT
        case PodatekWplaty.PIT4:
            return RodzajWplaty.PIT4
        case PodatekWplaty.PIT8AR:
            return RodzajWplaty.PIT8AR
        case PodatekWplaty.PIT_DANINA:
            return RodzajWplaty.PIT_DANINA
        case PodatekWplaty.PIT_ZALICZKA_ODSETKI:
            return RodzajWplaty.PIT_ZALICZKA_ODSETKI
        case PodatekWplaty.SRODOWISKO:
            return RodzajWplaty.SRODOWISKO
    assert_never(rodzaj)


def _okres_wplaty(rodzaj: PodatekWplaty, okres: Okres) -> str:
    miesiac = 12 if rodzaj in _ROCZNE else okres.do.month
    return f"{okres.do.year:04d}-{miesiac:02d}"


def _osoba_platnika(k: Kontekst, p: ZapiszWplatePodatku) -> int | None:
    # Cechy bierze się z ostatniego dnia okresu, którego wpłata dotyczy, bo forma za ten okres jest tą, która płaci.
    forma = k.firma.na_dzien(p.okres.do).forma
    if forma is Forma.SPOLKA_CYWILNA:
        if p.rodzaj in _NA_WSPOLNIKA:
            if p.wspolnik_id is None:
                raise Odmowa(
                    kod="rdzen.wplata_brak_wspolnika",
                    komunikat="Ten podatek płaci wspólnik.",
                    co_dalej="Wybierz wspólnika.",
                    pole="wspolnik_id",
                )
            return usluga_osoby.osoba_wspolnika(k, p.wspolnik_id)
        if p.wspolnik_id is not None:
            raise Odmowa(
                kod="rdzen.wplata_wspolnik_zbedny",
                komunikat="Ten podatek płaci spółka.",
                co_dalej="Zostaw wspólnika pustego.",
                pole="wspolnik_id",
            )
        return None
    if forma is Forma.SPOLKA_ZOO and p.rodzaj not in _SPOLKA_ZOO:
        raise Odmowa(
            kod="rdzen.wplata_nie_dla_spolki",
            komunikat="Spółka z o.o. nie płaci tego podatku za siebie.",
            co_dalej="Wpłatę CIT zapisz w dziale Rozliczenie.",
            pole="rodzaj",
        )
    # JDG i spółka z o.o. nie mają wspólnika, więc wpłata idzie na firmę.
    # Wskazany wspólnik to pomyłka w formularzu, więc program ją odrzuca zamiast pominąć.
    if p.wspolnik_id is not None:
        raise Odmowa(
            kod="rdzen.wplata_wspolnik_zbedny",
            komunikat="Ta forma firmy nie ma wspólnika, wpłata idzie na firmę.",
            co_dalej="Zostaw wspólnika pustego.",
            pole="wspolnik_id",
        )
    return None
