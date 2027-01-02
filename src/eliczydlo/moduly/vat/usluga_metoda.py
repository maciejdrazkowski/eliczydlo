"""Usługi metody kasowej VAT: wybór i rezygnacja z zapisem profilu, sprawdzenie utraty limitu i poziom limitu.

Wybór i rezygnacja liczą się bez zapisu, a zapis idzie przez rdzeń profilu VAT. Odczyty niczego nie zapisują.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_firma, usluga_profile
from eliczydlo.moduly.rdzen.dane_firma import ProfilVat, StatusRejestracji
from eliczydlo.moduly.rdzen.dane_profile import ZmienVat
from eliczydlo.moduly.vat import usluga_kasowa, usluga_limit, usluga_okres, usluga_wpis
from eliczydlo.moduly.vat.dane import (
    DaneRezygnacji,
    DaneUtraty,
    DaneWyboruKasowej,
    LimitZPoziomem,
    PodgladMetody,
    PokazLimit,
    PoziomLimitu,
    RodzajMalego,
    Sprzedaz,
    SprawdzMalego,
    SprawdzUtrate,
    UstawMetode,
    WynikMetody,
)
from eliczydlo.moduly.vat.dane_okres import RodzajOkresu
from eliczydlo.moduly.vat.dane_wpis import RodzajWpisu
from eliczydlo.moduly.vat.reguly_kasowa import WYBOR_KASOWA_REZYGNACJA, WYBOR_KASOWA_UTRATA, WYBOR_KASOWA_WYBOR
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = (
    "vat.kasowa_za_wczesnie",
    "vat.kasowa_nie_stosowana",
)

# Ewidencja sprzedaży roku to wpisy sprzedaży i raportu kasy, bo tylko one są sprzedażą w limicie metody kasowej.
_RODZAJE_SPRZEDAZY = (RodzajWpisu.SPRZEDAZ, RodzajWpisu.RAPORT_KASY)
_POZIOMY: dict[str, PoziomLimitu] = {
    "brak": PoziomLimitu.BRAK,
    "ostrzezenie": PoziomLimitu.OSTRZEZENIE,
    "alarm": PoziomLimitu.ALARM,
}


@dataclass(frozen=True, slots=True)
class _Plan:
    stosowana: bool
    zawiadomienie_do: date


def _dzien_przed(dzien: date) -> date:
    return dzien - timedelta(days=1)


def _stosuje_kasowa(profil: ProfilVat) -> bool:
    return profil.status is StatusRejestracji.CZYNNY and profil.metoda_kasowa is True


def _termin(obliczenie: Obliczenie, klucz: str) -> date:
    termin = obliczenie.termin(klucz)
    if termin is None:
        raise ValueError(f"Reguła nie ma terminu {klucz}, to błąd programu.")
    return termin.dzien


def _zawiadomienie_wyboru(k: Kontekst, od: date) -> date:
    maly = usluga_kasowa.maly_podatnik(k, SprawdzMalego(rok=od.year, rodzaj=RodzajMalego.SPRZEDAZ))
    kwartalnie = usluga_okres.rodzaj_okresu(k, Okres.miesiac(od.year, od.month)) is RodzajOkresu.KWARTAL
    obliczenie = policz(
        WYBOR_KASOWA_WYBOR,
        DaneWyboruKasowej(
            maly_podatnik=maly.ustalenie("maly_podatnik").wartosc is True,
            rozliczenie_kwartalne=kwartalnie,
        ),
        cechy=k.firma.na_dzien(od),
        na_dzien=od,
        przepisy=k.przepisy,
    )
    return _termin(obliczenie, "vat.kasowa_zawiadomienie")


def _poczatek_metody(k: Kontekst, od: date) -> date | None:
    # Metoda obowiązuje w ciągu sąsiednich okien profilu, więc cofamy się, dopóki dzień przed oknem ma metodę kasową.
    profil = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(od))
    if profil is None or not _stosuje_kasowa(profil):
        return None
    poczatek = profil.od
    poprzedni = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(poczatek))
    while poprzedni is not None and _stosuje_kasowa(poprzedni):
        poczatek = poprzedni.od
        poprzedni = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(poczatek))
    return poczatek


def _utrata_od_dnia(k: Kontekst, od: date) -> bool:
    # Utrata z art. 21 ust. 4 wyłącza metodę bez 12 miesięcy i bez zawiadomienia, gdy zaczyna się dokładnie od `od`.
    wynik = kasowa_sprawdz(k, SprawdzUtrate(rok=_dzien_przed(od).year))
    return wynik.ustalenie("utrata").wartosc is True and wynik.ustalenie("utrata_od").wartosc == od


def _rezygnacja(k: Kontekst, od: date) -> _Plan:
    stosowana_od = _poczatek_metody(k, od)
    if stosowana_od is None:
        raise Odmowa(
            kod="vat.kasowa_nie_stosowana",
            komunikat="Firma nie stosuje w tym dniu metody kasowej.",
            co_dalej="Sprawdź datę w ustawieniach VAT.",
            pole="od",
        )
    if _utrata_od_dnia(k, od):
        return _Plan(stosowana=False, zawiadomienie_do=od)
    obliczenie = policz(
        WYBOR_KASOWA_REZYGNACJA,
        DaneRezygnacji(stosowana_od=stosowana_od),
        cechy=k.firma.na_dzien(od),
        na_dzien=od,
        przepisy=k.przepisy,
    )
    if obliczenie.ustalenie("mozna").wartosc is not True:
        raise Odmowa(
            kod="vat.kasowa_za_wczesnie",
            komunikat="Z metody kasowej można zrezygnować dopiero po 12 miesiącach.",
            co_dalej="Wybierz późniejszy dzień.",
            pole="od",
        )
    return _Plan(stosowana=False, zawiadomienie_do=_termin(obliczenie, "vat.kasowa_rezygnacja"))


def _plan(k: Kontekst, u: UstawMetode) -> _Plan:
    if u.stosowana:
        return _Plan(stosowana=True, zawiadomienie_do=_zawiadomienie_wyboru(k, u.od))
    return _rezygnacja(k, u.od)


def podglad_ustaw_metode(k: Kontekst, u: UstawMetode) -> PodgladMetody:
    plan = _plan(k, u)
    return PodgladMetody(
        stosowana=plan.stosowana,
        od=u.od,
        zawiadomienie_do=plan.zawiadomienie_do,
        po_terminie=plan.zawiadomienie_do < k.zegar.dzis(),
    )


def ustaw_metode(k: Kontekst, u: UstawMetode) -> WynikMetody:
    plan = _plan(k, u)
    # Status i częstotliwość idą z okna na dzień zmiany, bo zmienia się tylko metoda kasowa.
    okno = usluga_firma.profil_vat_na_dzien(k, u.od)
    if okno is None or okno.podstawa is None:
        # Reguły już sprawdziły, że firma jest czynna, więc okno z podstawą musi istnieć.
        raise ValueError("Zmiana metody kasowej bez okna profilu VAT z podstawą to błąd programu.")
    wynik = usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(
            od=u.od,
            status=okno.status,
            czestotliwosc=okno.czestotliwosc,
            metoda_kasowa=plan.stosowana,
            podstawa=okno.podstawa,
        ),
    )
    return WynikMetody(
        profil_id=wynik.id,
        stosowana=plan.stosowana,
        od=u.od,
        zawiadomienie_do=plan.zawiadomienie_do,
    )


def _sprzedaz_roku(k: Kontekst, rok: int) -> tuple[Sprzedaz, ...]:
    wynik: list[Sprzedaz] = []
    for miesiac in range(1, 13):
        okres = Okres.miesiac(rok, miesiac)
        for wpis in usluga_wpis.ewidencja_okresu(k, okres).wiersze:
            if wpis.rodzaj not in _RODZAJE_SPRZEDAZY:
                continue
            # Kwoty wpisu to podstawa i podatek należny, więc ich suma daje sprzedaż brutto.
            brutto = sum((kwota.kwota for kwota in wpis.kwoty), Decimal(0))
            # O skutku decyduje kwartał, więc cała sprzedaż miesiąca idzie z ostatnim dniem miesiąca.
            wynik.append(Sprzedaz(id=str(wpis.id), dzien=okres.do, brutto=brutto))
    return tuple(wynik)


def kasowa_sprawdz(k: Kontekst, p: SprawdzUtrate) -> Obliczenie:
    dzien = date(p.rok, 12, 31)
    limit = usluga_kasowa.maly_podatnik(k, SprawdzMalego(rok=p.rok, rodzaj=RodzajMalego.SPRZEDAZ)).kwota("limit_zl")
    return policz(
        WYBOR_KASOWA_UTRATA,
        DaneUtraty(limit=limit.wartosc, sprzedaz=_sprzedaz_roku(k, p.rok)),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def limit_z_poziomem(k: Kontekst, p: PokazLimit) -> LimitZPoziomem:
    stan = usluga_limit.limit_zwolnienia(k, p)
    if not stan.zwolnienie:
        return LimitZPoziomem(stan=stan, poziom=PoziomLimitu.UTRATA)
    poziom = usluga_okres.limit_ostrzezenie(k, p.rok).ustalenie("poziom").wartosc
    if not isinstance(poziom, str) or poziom not in _POZIOMY:
        raise ValueError(f"Reguła ostrzeżenia ma poziom {poziom!r} spoza progów, to błąd programu.")
    return LimitZPoziomem(stan=stan, poziom=_POZIOMY[poziom])
