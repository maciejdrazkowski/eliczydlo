"""Usługa formy opodatkowania: czyta oświadczenia roku z rdzenia, liczy formę i zapisuje nowe oświadczenie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_forma import DaneFormy, FormaPit, Oswiadczenie, RodzajOswiadczenia, ZrodloDochodu
from eliczydlo.moduly.pit.reguly_forma import FORMA_OPODATKOWANIA
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.silnik.firma import Cechy, Ksiega, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

RODZAJ_FORMY = "pit.forma"
RODZAJ_UTRATY = "pit.utrata_liniowego"


@dataclass(frozen=True, slots=True)
class ZapiszOswiadczenieFormy:
    rok: int
    rodzaj: RodzajOswiadczenia
    zlozono: date
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class PokazForme:
    rok: int
    wspolnik_id: str | None


def forma_roku(k: Kontekst, rok: int, wspolnik_id: str | None = None) -> Obliczenie:
    dzien = date(rok, 12, 31)
    cechy = _cechy(k, dzien, wspolnik_id)
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    dane = DaneFormy(
        rok=rok,
        zrodlo=ZrodloDochodu.DZIALALNOSC,
        forma_poprzedniego_roku=_forma_poprzednia(k, rok, wspolnik_id),
        pierwszy_przychod=_pierwszy_przychod(k, rok, cechy),
        oswiadczenia=_oswiadczenia(k, rok, osoba_id),
        usluga_dla_pracodawcy=_utrata(k, rok, osoba_id),
    )
    return policz(FORMA_OPODATKOWANIA, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)


def zapisz_oswiadczenie_formy(k: Kontekst, p: ZapiszOswiadczenieFormy) -> Obliczenie:
    osoba_id = usluga_osoby.osoba_wspolnika(k, p.wspolnik_id)
    usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_FORMY, p.rodzaj.value, Okres.rok(p.rok), p.zlozono.isoformat(), p.zlozono, osoba_id
    )
    return forma_roku(k, p.rok, p.wspolnik_id)


def _cechy(k: Kontekst, dzien: date, wspolnik_id: str | None) -> Cechy:
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _forma_poprzednia(k: Kontekst, rok: int, wspolnik_id: str | None) -> FormaPit | None:
    try:
        cechy = _cechy(k, date(rok - 1, 12, 31), wspolnik_id)
    except Odmowa:
        # Brak firmy albo wspólnika na koniec poprzedniego roku oznacza pierwszy rok, więc forma jeszcze nie istnieje.
        return None
    match cechy.opodatkowanie:
        case Opodatkowanie.SKALA:
            return FormaPit.SKALA
        case Opodatkowanie.LINIOWY:
            return FormaPit.LINIOWY
        case Opodatkowanie.RYCZALT:
            return FormaPit.RYCZALT
        case Opodatkowanie.CIT | Opodatkowanie.CIT_ESTONSKI | Opodatkowanie.U_WSPOLNIKOW:
            # Spółka z o.o. i spółka cywilna nie mają własnej formy PIT, więc nie ma z czego przejąć wyboru.
            return None
        case _:
            assert_never(cechy.opodatkowanie)


def _pierwszy_przychod(k: Kontekst, rok: int, cechy: Cechy) -> date | None:
    okres = Okres.rok(rok)
    # Księgi importuje się dopiero tutaj, bo usługi ksiąg wołają pit i odwrotny import zamknąłby cykl.
    match cechy.ksiega:
        case Ksiega.KPIR:
            from eliczydlo.moduly.kpir import usluga as usluga_kpir

            dni = usluga_kpir.przychody_dni(k, okres)
        case Ksiega.KSIEGI_RACHUNKOWE:
            from eliczydlo.moduly.ksiegi import usluga_podatek

            dni = usluga_podatek.przychody_dni(k, okres)
        case Ksiega.EWIDENCJA_RYCZALTU:
            # Ewidencja ryczałtu nie ma przychodów według dni w tej usłudze, więc wyboru nie da się policzyć.
            raise Odmowa(
                "pit.forma_przychod_nieznany",
                "Program nie zna jeszcze pierwszego przychodu z ewidencji ryczałtu według dni.",
                "Sprawdź wybór formy w rozliczeniu ryczałtu.",
            )
        case _:
            assert_never(cechy.ksiega)
    return min((przychod.dzien for przychod in dni), default=None)


def _oswiadczenia(k: Kontekst, rok: int, osoba_id: int | None) -> tuple[Oswiadczenie, ...]:
    return tuple(
        Oswiadczenie(rodzaj=RodzajOswiadczenia(wpis.kod), zlozono=date.fromisoformat(wpis.wartosc))
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_FORMY, Okres.rok(rok))
        if wpis.osoba_id == osoba_id
    )


def _utrata(k: Kontekst, rok: int, osoba_id: int | None) -> date | None:
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_UTRATY, str(rok), Okres.rok(rok), osoba_id)
    return None if wpis is None else date.fromisoformat(wpis.wartosc)
