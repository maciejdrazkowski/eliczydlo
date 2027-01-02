"""Operacje zwolnienia z zaliczek: zapis oświadczenia i odpowiedzi, zapis utraty oraz odczyt stanu roku."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_zwolnienie
from eliczydlo.moduly.pit.dane_zapis_zwolnienia import (
    PokazZwolnienie,
    StanZwolnienia,
    ZapiszUtrate,
    ZapiszZwolnienie,
)
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_zaliczek
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

# Wspólnika wybiera się tylko w spółce cywilnej, bo tylko tam podatek płaci wspólnik.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))
_COFNIECIE_WPISU = "Cofnij wpis na liście wpisów."


def _dzien_roku(rok: int) -> date:
    # Zwolnienie dotyczy całego roku, więc operacja liczy się na jego ostatni dzień.
    return date(rok, 12, 31)


def _dzien_zapisu(p: ZapiszZwolnienie) -> date:
    return _dzien_roku(p.rok)


def _dzien_utraty(p: ZapiszUtrate) -> date:
    return _dzien_roku(p.rok_zwolnienia)


def _dzien_odczytu(p: PokazZwolnienie) -> date:
    return _dzien_roku(p.rok)


def _zapisz(k: Kontekst, p: ZapiszZwolnienie) -> StanZwolnienia:
    return usluga_zwolnienie.zapisz_zwolnienie(k, p)


def _zapisz_utrate(k: Kontekst, p: ZapiszUtrate) -> StanZwolnienia:
    return usluga_zwolnienie.zapisz_utrate(k, p)


def _pokaz(k: Kontekst, p: PokazZwolnienie) -> StanZwolnienia:
    return usluga_zwolnienie.zwolnienie_roku_podatnika(k, p.rok, p.wspolnik_id)


def _zdanie(s: StanZwolnienia) -> str:
    if s.obliczenie is None:
        return f"Za rok {s.rok} nie zgłoszono zwolnienia z zaliczek."
    if s.obliczenie.ustalenie("zwolniony").wartosc is True:
        zdanie = f"Zwolnienie z zaliczek za rok {s.rok} obowiązuje."
    else:
        zdanie = f"Zwolnienie z zaliczek za rok {s.rok} nie obowiązuje."
    if s.utrata is not None and s.utrata.ustalenie("traci").wartosc is True:
        zdanie += " Prawo do zwolnienia zostało utracone."
    return zdanie


OPERACJE_ZWOLNIENIA: tuple[
    Operacja[ZapiszZwolnienie, StanZwolnienia, Never, Never]
    | Operacja[ZapiszUtrate, StanZwolnienia, Never, Never]
    | Operacja[PokazZwolnienie, StanZwolnienia, Never, Never],
    ...,
] = (
    Operacja(
        klucz="pit.zwolnienie_zapisz",
        nazwa="Zwolnienie z zaliczek",
        opis=(
            "Oświadczenie o zwolnieniu z zaliczek dla rozpoczynających działalność i odpowiedzi do niego. "
            "Program liczy zwolnienie po zapisie."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZwolnienie,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(nazwa="oswiadczenie", etykieta="Dzień złożenia oświadczenia"),
            PoleWejscia(nazwa="pierwszy_raz", etykieta="Pierwszy raz w działalności"),
            PoleWejscia(nazwa="maly_przedsiebiorca", etykieta="Mały przedsiębiorca przed rokiem zwolnienia"),
            PoleWejscia(nazwa="majatek_rodziny", etykieta="Wartość majątku rodziny w złotych"),
            PoleWejscia(nazwa="przychod_przed", etykieta="Przychód z czasu sprzed programu w złotych"),
            PoleWejscia(
                nazwa="etaty_przed",
                etykieta="Zatrudnienie w miesiącach sprzed programu",
                pozycje=(
                    PoleWejscia(nazwa="miesiac", etykieta="Miesiąc"),
                    PoleWejscia(nazwa="etaty", etykieta="Liczba etatów"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
        dzien=_dzien_zapisu,
        dostepnosc=dostepnosc_zaliczek,
    ),
    Operacja(
        klucz="pit.zwolnienie_utrata_zapisz",
        nazwa="Utrata zwolnienia z zaliczek",
        opis="Dzień, w którym przestał obowiązywać warunek zwolnienia, i dane do ustalenia skutku utraty.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUtrate,
        wykonaj=_zapisz_utrate,
        pola=(
            PoleWejscia(nazwa="rok_zwolnienia", etykieta="Rok zwolnienia"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(nazwa="dzien_utraty", etykieta="Dzień utraty zwolnienia"),
            PoleWejscia(nazwa="likwidacja_lub_upadlosc", etykieta="Likwidacja albo upadłość działalności"),
            PoleWejscia(nazwa="zaleglosc", etykieta="Zaległość z podatków, ceł i składek"),
            PoleWejscia(
                nazwa="przychod_roku",
                etykieta="Przychód z roku zwolnienia",
                podpowiedz="Wpisz tylko, gdy rok zamknięto, a program nie ma przychodów z ksiąg.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="etaty_najwyzsze",
                etykieta="Najwyższe zatrudnienie w poprzednim roku",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="etaty", etykieta="Zatrudnienie bieżące", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
        dzien=_dzien_utraty,
        dostepnosc=dostepnosc_zaliczek,
    ),
    Operacja(
        klucz="pit.zwolnienie",
        nazwa="Zwolnienie z zaliczek za rok",
        opis="Czy za rok obowiązuje zwolnienie z zaliczek i jak wypadł warunek każdego przepisu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZwolnienie,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien_odczytu,
        dostepnosc=dostepnosc_zaliczek,
        menu=Menu("Podatki", 25),
    ),
)
