"""Operacje formy opodatkowania: zapis oświadczenia o skali, liniowym albo ryczałcie i odczyt wyniku roku."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit.dane_forma import RodzajOswiadczenia
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_formy
from eliczydlo.moduly.pit.usluga_forma import (
    PokazForme,
    WynikZapisuFormy,
    ZapiszOswiadczenieFormy,
    forma_roku,
    zapisz_oswiadczenie_formy,
)
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.wybor import Dostepnosc, Gdy

_NAZWY_RODZAJU = (
    (RodzajOswiadczenia.LINIOWY, "Podatek liniowy"),
    (RodzajOswiadczenia.REZYGNACJA_Z_LINIOWEGO, "Rezygnacja z podatku liniowego"),
    (RodzajOswiadczenia.RYCZALT, "Ryczałt"),
    (RodzajOswiadczenia.REZYGNACJA_Z_RYCZALTU, "Rezygnacja z ryczałtu"),
)

_NAZWY_FORMY = {"SKALA": "Skala podatkowa", "LINIOWY": "Podatek liniowy", "RYCZALT": "Ryczałt"}

# Wspólnik wybiera się tylko w spółce cywilnej, bo tylko tam oświadczenie należy do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))


def _dzien(p: ZapiszOswiadczenieFormy | PokazForme) -> date:
    # Forma dotyczy całego roku, więc operacja liczy się na jego ostatni dzień.
    return date(p.rok, 12, 31)


def _dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    return dostepnosc_formy(k, dzien)


def _zapisz(k: Kontekst, p: ZapiszOswiadczenieFormy) -> WynikZapisuFormy:
    return zapisz_oswiadczenie_formy(k, p)


def _pokaz(k: Kontekst, p: PokazForme) -> Obliczenie:
    return forma_roku(k, p.rok, p.wspolnik_id)


def _zdanie_formy(rok: int, forma: str, spoznione: bool, utrata: bool) -> str:
    zdania = [f"Forma za rok {rok}: {_NAZWY_FORMY[forma].lower()}."]
    if spoznione:
        zdania.append("Oświadczenie złożono po terminie, więc nie zmieniło formy.")
    if utrata:
        zdania.append("Przychody od pracodawcy wyłączają podatek liniowy od początku roku.")
    return " ".join(zdania)


def _zdanie(o: Obliczenie) -> str:
    return _zdanie_formy(
        o.dzien.year,
        str(o.ustalenie("forma").wartosc),
        o.ustalenie("spoznione").wartosc is True,
        o.ustalenie("utrata_liniowego").wartosc is True,
    )


def _zdanie_zapisu(w: WynikZapisuFormy) -> str:
    if w.forma is None:
        return f"Oświadczenie zapisano. Formy za rok {w.rok} nie policzono: {w.powod_braku}"
    return "Oświadczenie zapisano. " + _zdanie_formy(w.rok, w.forma, w.spoznione, w.utrata)


OPERACJE_FORMY: tuple[
    Operacja[ZapiszOswiadczenieFormy, WynikZapisuFormy, Never, Never] | Operacja[PokazForme, Obliczenie, Never, Never],
    ...,
] = (
    Operacja(
        klucz="pit.forma_oswiadczenie",
        nazwa="Oświadczenie o formie opodatkowania",
        opis=(
            "Oświadczenie o skali, podatku liniowym albo ryczałcie za rok. Program liczy formę po zapisie. "
            "Pismo można złożyć też przez CEIDG, program go nie wysyła."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOswiadczenieFormy,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="rodzaj", etykieta="Co oświadczono", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia oświadczenia"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis na liście wpisów.",
        dzien=_dzien,
        dostepnosc=_dostepnosc,
    ),
    Operacja(
        klucz="pit.forma",
        nazwa="Forma opodatkowania",
        opis="Forma, w jakiej program liczy podatek za rok: skala, podatek liniowy albo ryczałt.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazForme,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien,
        dostepnosc=_dostepnosc,
        menu=Menu("Podatki", 15),
    ),
)
