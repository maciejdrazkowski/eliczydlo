"""Usługa terminów ZUS właściciela: składki, zgłoszenia, Mały ZUS Plus i początek chorobowego."""

from __future__ import annotations

from datetime import date, timedelta
from typing import assert_never

from eliczydlo.moduly.zus.dane_terminy import (
    DaneChorobowego,
    DaneTerminu,
    DaneTerminuMzp,
    DaneZgloszenia,
    Platnik,
    PlatnikSkladek,
    Zdarzenie,
)
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_CHOROBOWEGO, WYBOR_MZP, WYBOR_SKLADEK, WYBOR_ZGLOSZENIA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor


def sprawdz_platnika(p: PlatnikSkladek) -> None:
    match p.rodzaj:
        case Platnik.WLASCICIEL:
            if p.osoba_id is None:
                raise Odmowa(
                    "zus.brak_osoby_platnika",
                    "Nie wskazano, za kogo są składki.",
                    "Wybierz wspólnika.",
                    pole="platnik",
                )
        case Platnik.FIRMA:
            if p.osoba_id is not None:
                raise Odmowa(
                    "zus.osoba_przy_firmie",
                    "Składek firmy nie przypisuje się do osoby.",
                    "Zostaw pole osoby puste.",
                    pole="platnik",
                )
        case _:
            assert_never(p.rodzaj)


def termin_skladek(k: Kontekst, miesiac: Okres, platnik: Platnik) -> Termin:
    # Wersję terminu wybiera 15. dzień następnego miesiąca, jak w opisie kroku.
    na_dzien = _pietnasty_nastepnego(miesiac.do)
    return _termin(_licz(k, WYBOR_SKLADEK, DaneTerminu(platnik, miesiac), na_dzien), "zus.termin_skladek")


def termin_zgloszenia(k: Kontekst, dzien: date) -> Termin:
    dane = DaneZgloszenia(zdarzenie=Zdarzenie.POWSTANIE_OBOWIAZKU, dzien=dzien, mzp=False)
    return _termin(_licz(k, WYBOR_ZGLOSZENIA, dane, dzien), "zus.termin_zgloszenia")


def termin_mzp(k: Kontekst, zmiana: date) -> date:
    return _termin(_licz(k, WYBOR_MZP, DaneTerminuMzp(zmiana=zmiana), zmiana), "zus.termin_zgloszenia").dzien


def poczatek_chorobowego(k: Kontekst, dane: DaneChorobowego) -> Obliczenie:
    return _licz(k, WYBOR_CHOROBOWEGO, dane, dane.powstanie)


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def _termin(obliczenie: Obliczenie, klucz: str) -> Termin:
    termin = obliczenie.termin(klucz)
    if termin is None:
        raise ValueError(f"Reguła {obliczenie.regula} nie zapisała terminu {klucz}.")
    return termin


def _pietnasty_nastepnego(dzien: date) -> date:
    pierwszy = dzien + timedelta(days=1)
    return date(pierwszy.year, pierwszy.month, 15)
