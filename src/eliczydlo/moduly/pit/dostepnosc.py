"""Dostępność operacji zaliczek i formy: czy program liczy dla cech firmy na dany dzień, a jeśli nie, dlaczego."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt
from eliczydlo.silnik.firma import Cechy, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.wybor import Brak, Dostepnosc, Stan, Wybor

# Zaliczki liczy się na skali i liniowym, a spółka cywilna ma być liczona przez wspólnika, więc operacja też się pokazuje.
_LICZY_ZALICZKI = (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.U_WSPOLNIKOW)
# Wybór formy dotyczy też ryczałtu, bo to właśnie on jest jedną z możliwych form.
_LICZY_FORME = (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT, Opodatkowanie.U_WSPOLNIKOW)


def dostepnosc_zaliczek(k: Kontekst, dzien: date) -> Dostepnosc:
    return _dostepnosc(k.firma.na_dzien(dzien).opodatkowanie, _LICZY_ZALICZKI, dzien)


def dostepnosc_formy(k: Kontekst, dzien: date) -> Dostepnosc:
    return _dostepnosc(k.firma.na_dzien(dzien).opodatkowanie, _LICZY_FORME, dzien)


def dostepnosc_osoby[D](wybor: Wybor[D], cechy: Cechy, dzien: date) -> Dostepnosc:
    # Spółka cywilna nie płaci PIT sama: operację liczy wspólnik, a jego cechy sprawdza reguła przy wyborze wspólnika.
    # Gdyby bramka oddała odmowę na cechach spółki, wspólnik nigdy nie dostałby wyniku.
    if cechy.opodatkowanie is Opodatkowanie.U_WSPOLNIKOW:
        return Dostepnosc(Stan.LICZY, None)
    return wybor.dostepnosc(cechy, dzien)


def _dostepnosc(opodatkowanie: Opodatkowanie, liczy: tuple[Opodatkowanie, ...], dzien: date) -> Dostepnosc:
    if opodatkowanie in liczy:
        return Dostepnosc(Stan.LICZY, None)
    brak = brak_ryczalt(dzien) if opodatkowanie is Opodatkowanie.RYCZALT else brak_nie_osoba(dzien)
    return Dostepnosc(brak.stan, _opis(brak))


def _opis(brak: Brak) -> OpisOdmowy:
    return OpisOdmowy(
        kod=brak.kod,
        komunikat=brak.komunikat,
        co_dalej=brak.co_dalej,
        pole=None,
        przepisy=brak.przepisy,
    )
