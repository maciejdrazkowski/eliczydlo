"""Usługa formy opodatkowania: czyta oświadczenia roku z rdzenia, liczy formę i zapisuje nowe oświadczenie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_forma import DaneFormy, FormaPit, Oswiadczenie, RodzajOswiadczenia, ZrodloDochodu
from eliczydlo.moduly.pit.reguly_forma import FORMA_OPODATKOWANIA, OD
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


@dataclass(frozen=True, slots=True)
class WynikZapisuFormy:
    # Oświadczenie jest zapisane, więc wynik mówi, czy formę roku dało się policzyć i dlaczego nie.
    rok: int
    forma: str | None
    powod_braku: str | None
    spoznione: bool
    utrata: bool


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


def zapisz_oswiadczenie_formy(k: Kontekst, p: ZapiszOswiadczenieFormy) -> WynikZapisuFormy:
    _sprawdz_przed_zapisem(k, p)
    osoba_id = usluga_osoby.osoba_wspolnika(k, p.wspolnik_id)
    usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_FORMY, p.rodzaj.value, Okres.rok(p.rok), p.zlozono.isoformat(), p.zlozono, osoba_id
    )
    try:
        obliczenie = forma_roku(k, p.rok, p.wspolnik_id)
    except Odmowa as blad:
        # Zapis już jest w bazie, więc odmowa liczenia nie cofa oświadczenia, tylko wraca jako powód w wyniku.
        return WynikZapisuFormy(
            rok=p.rok, forma=None, powod_braku=blad.komunikat, spoznione=False, utrata=False
        )
    return WynikZapisuFormy(
        rok=p.rok,
        forma=str(obliczenie.ustalenie("forma").wartosc),
        powod_braku=None,
        spoznione=obliczenie.ustalenie("spoznione").wartosc is True,
        utrata=obliczenie.ustalenie("utrata_liniowego").wartosc is True,
    )


def _sprawdz_przed_zapisem(k: Kontekst, p: ZapiszOswiadczenieFormy) -> None:
    # Błędne oświadczenie odmawia przed zapisem. Bez tego wpis zapisałby się bez wspólnika albo bez reguły roku.
    if p.rok < OD.year:
        raise Odmowa(
            "pit.forma_rok_bez_reguly",
            "Program nie zna reguły wyboru formy za ten rok.",
            "Oświadczenie dotyczy roku od 2026.",
            pole="rok",
        )
    if p.wspolnik_id is None and k.firma.na_dzien(date(p.rok, 12, 31)).opodatkowanie is Opodatkowanie.U_WSPOLNIKOW:
        raise Odmowa(
            "pit.forma_brak_wspolnika",
            "W spółce cywilnej oświadczenie dotyczy konkretnego wspólnika.",
            "Wybierz wspólnika, którego dotyczy oświadczenie.",
            pole="wspolnik_id",
        )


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
    # Przychody według dni czyta moduł księgi. Żadnego takiego modułu w tym drzewie nie ma, więc wyboru nie da się policzyć.
    match cechy.ksiega:
        case Ksiega.KPIR | Ksiega.KSIEGI_RACHUNKOWE | Ksiega.EWIDENCJA_RYCZALTU:
            raise Odmowa(
                "pit.forma_przychod_nieznany",
                "Program nie zna jeszcze pierwszego przychodu z tej księgi według dni.",
                "Sprawdź wybór formy w rozliczeniu.",
            )
        case _:
            assert_never(cechy.ksiega)


def _oswiadczenia(k: Kontekst, rok: int, osoba_id: int | None) -> tuple[Oswiadczenie, ...]:
    return tuple(
        Oswiadczenie(rodzaj=RodzajOswiadczenia(wpis.kod), zlozono=date.fromisoformat(wpis.wartosc))
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_FORMY, Okres.rok(rok))
        if wpis.osoba_id == osoba_id
    )


def _utrata(k: Kontekst, rok: int, osoba_id: int | None) -> date | None:
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_UTRATY, str(rok), Okres.rok(rok), osoba_id)
    return None if wpis is None else date.fromisoformat(wpis.wartosc)
