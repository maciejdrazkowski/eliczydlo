"""Operacje utraty zwolnienia inwestycji: zapis i cofnięcie utraty oraz wpłata na podatek po utracie."""

from __future__ import annotations

from typing import Never

from datetime import date

from eliczydlo.moduly.pit import usluga_inwestycje_utrata
from eliczydlo.moduly.pit.dane_inwestycje_utrata import (
    CofnijUtrate,
    WpiszWplateUtraty,
    WynikUtraty,
    ZapiszUtrate,
    ZapisanaUtrata,
    ZapisanaWplataUtraty,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

# Wspólnik wybiera się tylko w spółce cywilnej, bo tylko tam dane należą do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

_COFNIECIE_UTRATY = "Wpisz utratę jeszcze raz."
_COFNIECIE_WPLATY = "Wpłatę cofniesz na liście wpisów."


def _dzien_utraty(p: ZapiszUtrate) -> date:
    return p.dzien_utraty


def _zdanie_utraty(w: ZapisanaUtrata) -> str:
    return w.zdanie


def _zdanie_wplaty(w: ZapisanaWplataUtraty) -> str:
    return w.zdanie


def _zdanie_cofniecia(w: WynikUtraty) -> str:
    return w.zdanie


def _zapisz(k: Kontekst, p: ZapiszUtrate) -> ZapisanaUtrata:
    return usluga_inwestycje_utrata.zapisz_utrate(k, p)


def _cofnij(k: Kontekst, p: CofnijUtrate) -> WynikUtraty:
    cofniecie_id = usluga_inwestycje_utrata.cofnij_utrate(k, p)
    return WynikUtraty(cofniecie_id, "Cofnięto utratę zwolnienia.")


def _wplata(k: Kontekst, p: WpiszWplateUtraty) -> ZapisanaWplataUtraty:
    return usluga_inwestycje_utrata.zapisz_wplate_utraty(k, p)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaUtraty = (
    Operacja[ZapiszUtrate, ZapisanaUtrata, Never, Never]
    | Operacja[CofnijUtrate, WynikUtraty, Never, Never]
    | Operacja[WpiszWplateUtraty, ZapisanaWplataUtraty, Never, Never]
)

OPERACJE_INWESTYCJI_UTRATY: tuple[OperacjaUtraty, ...] = (
    Operacja(
        klucz="pit.inwestycja_utrata_zapisz",
        nazwa="Zapisz utratę zwolnienia",
        opis=(
            "Utrata decyzji SSE albo PSI w roku. Program liczy podatek do zapłaty i termin, "
            "a w grudniu utrata wchodzi do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUtrate,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="inwestycja_id", etykieta="Numer inwestycji"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Puste w jednoosobowej działalności. W spółce cywilnej wybierz wspólnika.",
                nieobowiazkowe=True,
                gdy=_GDY_WSPOLNIK,
            ),
            PoleWejscia(nazwa="dzien_utraty", etykieta="Dzień utraty zwolnienia"),
            PoleWejscia(
                nazwa="wplaty_kwartalne",
                etykieta="Wpłaty zaliczek są kwartalne",
                podpowiedz="Zaznacz, gdy zaliczki płaci się co kwartał, a nie co miesiąc.",
            ),
            PoleWejscia(
                nazwa="jedna_decyzja_albo_osobne_ksiegi",
                etykieta="Jedna decyzja albo osobne księgi dla tej pomocy",
                podpowiedz="Wtedy podatek liczy się z dochodu, a nie z najwyższej pomocy.",
            ),
            PoleWejscia(
                nazwa="podatek_niezaplacony",
                etykieta="Podatek niezapłacony od dochodu, w złotych z groszami",
                podpowiedz="Używany tylko przy jednej decyzji albo osobnych księgach.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_utraty),
        cofniecie=_COFNIECIE_UTRATY,
        cofa_operacja=CofaOperacja(operacja="pit.inwestycja_utrata_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_utraty,
    ),
    Operacja(
        klucz="pit.inwestycja_utrata_cofnij",
        nazwa="Cofnij utratę zwolnienia",
        opis="Cofnięcie zdejmuje utratę z rozliczenia, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijUtrate,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer utraty"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie=_COFNIECIE_UTRATY,
    ),
    Operacja(
        klucz="pit.inwestycja_utrata_wplata",
        nazwa="Zapisz wpłatę podatku po utracie",
        opis="Wpłata na podatek po utracie zwolnienia, która zaliczy się na najstarszy dług",
        skutek=Skutek.ZAPIS,
        polecenie=WpiszWplateUtraty,
        wykonaj=_wplata,
        pola=(
            PoleWejscia(nazwa="utrata_id", etykieta="Numer utraty"),
            PoleWejscia(nazwa="data", etykieta="Dzień wpłaty"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota wpłaty, w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wplaty),
        cofniecie=_COFNIECIE_WPLATY,
        cofa_operacja=CofaOperacja(
            operacja="rdzen.wpis_cofnij",
            pole_polecenia="wpis_id",
            pole_wyniku="id",
            dodatkowe=(("tabela", "tabela"),),
        ),
    ),
)
