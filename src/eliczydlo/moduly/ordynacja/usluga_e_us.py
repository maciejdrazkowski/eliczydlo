"""Usługa pism automatycznych w e-US: liczenie reguł z kontekstem, okresy bez odsetek i potwierdzenia monitoringu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_e_us import (
    DaneKorektyOrganu,
    DanePismaAutomatycznego,
    DaneWplatyPoAkceptacji,
    DaneZadaniaJpk,
    PotwierdzMonitoring,
    PotwierdzonyMonitoring,
    PytanieBezOdsetek,
)
from eliczydlo.moduly.ordynacja.dane_odsetki import OkresBezOdsetek, PowodBezOdsetek
from eliczydlo.moduly.ordynacja.reguly_e_us import (
    KOREKTA_ORGANU,
    PISMO_AUTOMATYCZNE,
    WPLATA_PO_AKCEPTACJI,
    ZADANIE_JPK,
)
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("ordynacja.jedno_zdarzenie",)

_RODZAJ_MONITORINGU = "ordynacja.monitoring"
_POTWIERDZONE = "potwierdzone"


def _rok(rok: int) -> Okres:
    return Okres(date(rok, 1, 1), date(rok, 12, 31))


def pismo_automatyczne(k: Kontekst, d: DanePismaAutomatycznego) -> Obliczenie:
    return policz(
        PISMO_AUTOMATYCZNE, d, cechy=k.firma.na_dzien(d.termin_zlozenia), na_dzien=d.termin_zlozenia,
        przepisy=k.przepisy,
    )


def wplata_po_akceptacji(k: Kontekst, d: DaneWplatyPoAkceptacji) -> Obliczenie:
    return policz(
        WPLATA_PO_AKCEPTACJI, d, cechy=k.firma.na_dzien(d.termin_platnosci), na_dzien=d.termin_platnosci,
        przepisy=k.przepisy,
    )


def korekta_organu(k: Kontekst, d: DaneKorektyOrganu) -> Obliczenie:
    return policz(
        KOREKTA_ORGANU, d, cechy=k.firma.na_dzien(d.termin_platnosci), na_dzien=d.termin_platnosci,
        przepisy=k.przepisy,
    )


def zadanie_jpk(k: Kontekst, d: DaneZadaniaJpk) -> Obliczenie:
    return policz(ZADANIE_JPK, d, cechy=k.firma.na_dzien(d.dzien), na_dzien=d.dzien, przepisy=k.przepisy)


def _okres(o: Obliczenie, powod: PowodBezOdsetek) -> OkresBezOdsetek | None:
    # Reguła ustawia `bez_odsetek` przy zapłacie bez odsetek, a daty okresu tylko przy zapłacie po terminie.
    # Zapłata w dniu terminu płatności nie rodzi odsetek, ale okres jest pusty, więc brak dat oznacza brak okresu.
    if o.ustalenie("bez_odsetek").wartosc is not True:
        return None
    if not any(ustalenie.klucz == "bez_odsetek_od" for ustalenie in o.ustalenia):
        return None
    od = o.ustalenie("bez_odsetek_od").wartosc
    do = o.ustalenie("bez_odsetek_do").wartosc
    if not isinstance(od, date) or not isinstance(do, date):
        raise ValueError("Okres bez odsetek bez dat z reguły.")
    return OkresBezOdsetek(Okres(od, do), powod)


def okres_bez_odsetek(k: Kontekst, p: PytanieBezOdsetek) -> OkresBezOdsetek | None:
    if p.korekta is not None and p.wplata is not None:
        raise Odmowa(
            "ordynacja.jedno_zdarzenie",
            "Podaj korektę albo wpłatę, nie oba zdarzenia naraz.",
            "Policz je osobno.",
            pole="korekta",
        )
    if p.korekta is None and p.wplata is None:
        raise Odmowa(
            "ordynacja.jedno_zdarzenie",
            "Podaj korektę albo wpłatę.",
            "Wybierz jedno zdarzenie.",
            pole="korekta",
        )
    if p.korekta is not None:
        return _okres(korekta_organu(k, p.korekta), PowodBezOdsetek.KOREKTA_ORGANU)
    if p.wplata is None:
        raise ValueError("Pytanie bez odsetek bez zdarzenia.")
    return _okres(wplata_po_akceptacji(k, p.wplata), PowodBezOdsetek.WPLATA_PO_AKCEPTACJI)


def potwierdz_monitoring(k: Kontekst, p: PotwierdzMonitoring) -> PotwierdzonyMonitoring:
    okres = _rok(p.rok)
    # Drugie potwierdzenie tej samej publikacji w tym roku oddaje istniejący wpis, żeby nie było dwóch.
    for wpis in rdzen_zapisy.oswiadczenia(k, _RODZAJ_MONITORINGU, okres):
        if wpis.kod == p.identyfikator and wpis.wartosc == _POTWIERDZONE:
            return PotwierdzonyMonitoring(wpis.id, p.identyfikator, p.rok)
    wpis_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, _RODZAJ_MONITORINGU, p.identyfikator, okres, _POTWIERDZONE, k.zegar.dzis()
    )
    return PotwierdzonyMonitoring(wpis_id, p.identyfikator, p.rok)


def potwierdzone(k: Kontekst, rok: int) -> tuple[str, ...]:
    return tuple(
        wpis.kod
        for wpis in rdzen_zapisy.oswiadczenia(k, _RODZAJ_MONITORINGU, _rok(rok))
        if wpis.wartosc == _POTWIERDZONE
    )
