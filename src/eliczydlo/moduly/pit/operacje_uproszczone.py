"""Operacja podstawy zaliczek uproszczonych: zapis dochodu z zeznania i dnia jego złożenia."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.pit import usluga_uproszczona
from eliczydlo.moduly.pit.dane_uproszczone import PodstawyUproszczonej, ZapiszPodstaweUproszczonej
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_osoby
from eliczydlo.moduly.pit.reguly_uproszczone import OD, UPROSZCZONA
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Dostepnosc, Gdy


def _dzien(p: ZapiszPodstaweUproszczonej) -> date:
    # Dzień złożenia decyduje, który rok zaliczek podstawa obsłuży, więc to on wybiera formę na ten dzień.
    # Zeznanie złożone przed początkiem reguły obsługuje zaliczki od tego początku, więc dzień go nie przekracza.
    return max(p.zlozono, OD)


def _dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    return dostepnosc_osoby(UPROSZCZONA, k.firma.na_dzien(dzien), dzien)


def _kwota(wartosc: Decimal | None) -> str:
    return "brak" if wartosc is None else kwota_tekst(wartosc)


def _zdanie(w: PodstawyUproszczonej) -> str:
    return (
        "Podstawy zaliczek uproszczonych po zapisie: rok wcześniej "
        f"{_kwota(w.rok_wczesniej)}, dwa lata wcześniej {_kwota(w.dwa_lata_wczesniej)}."
    )


OPERACJE_UPROSZCZONE: tuple[Operacja[ZapiszPodstaweUproszczonej, PodstawyUproszczonej, Never, Never], ...] = (
    Operacja(
        klucz="pit.uproszczona_podstawa_zapisz",
        nazwa="Podstawa zaliczek uproszczonych",
        opis=(
            "Zapisuje dochód z zeznania za dany rok i dzień jego złożenia. "
            "Podstawa służy do zaliczek w roku po złożeniu zeznania."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPodstaweUproszczonej,
        wykonaj=usluga_uproszczona.zapisz_podstawe_uproszczonej,
        pola=(
            PoleWejscia(nazwa="rok_dochodu", etykieta="Rok dochodu, za który złożono zeznanie"),
            PoleWejscia(nazwa="zlozono", etykieta="Data złożenia zeznania"),
            PoleWejscia(nazwa="korekta", etykieta="Czy to korekta tego zeznania?"),
            PoleWejscia(
                nazwa="dochod",
                etykieta="Dochód z działalności, w złotych z groszami, puste zostawia zapisaną kwotę",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij wpis na liście wpisów.",
        dzien=_dzien,
        dostepnosc=_dostepnosc,
    ),
)
