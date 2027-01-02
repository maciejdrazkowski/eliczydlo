"""Operacje składki zdrowotnej właściciela: wpis kwoty i oświadczenia, które dają zwolnienia i składkę kwotową. Zapis bez potwierdzenia."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_zdrowotna_wpisy
from eliczydlo.moduly.zus.dane_zdrowotna import (
    NAZWY_KWOT,
    NAZWY_OSWIADCZEN,
    KodKwoty,
    KodOswiadczenia,
    WpisZdrowotnej,
    ZapiszKwoteZdrowotnej,
    ZapiszOswiadczenieZdrowotnej,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# Osoby, którym składka zdrowotna właściciela dotyczy: właściciel, wspólnik i osoba współpracująca.
_ROLE_DO_WYBORU = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Formularz nie ma domyślnej osoby, więc każdy zapis wskazuje ją sam.
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_DO_WYBORU
    )


def _zdanie(w: WpisZdrowotnej) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaZdrowotnej = (
    Operacja[ZapiszKwoteZdrowotnej, WpisZdrowotnej, Never, Never]
    | Operacja[ZapiszOswiadczenieZdrowotnej, WpisZdrowotnej, Never, Never]
)

OPERACJE: tuple[OperacjaZdrowotnej, ...] = (
    Operacja(
        klucz="zus.zdrowotna_kwota_zapisz",
        nazwa="Kwota składki zdrowotnej",
        opis=(
            "Kwota za miesiąc albo ciąg miesięcy, którą składka zdrowotna właściciela bierze pod uwagę: "
            "emerytura, zasiłek macierzyński, przychody i koszty z zawieszenia albo innej działalności."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKwoteZdrowotnej,
        wykonaj=usluga_zdrowotna_wpisy.zapisz_kwote,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(
                nazwa="kod",
                etykieta="Rodzaj kwoty",
                nazwy=tuple((kod, NAZWY_KWOT[kod]) for kod in KodKwoty),
            ),
            PoleWejscia(nazwa="okres", etykieta="Okres", podpowiedz="Miesiąc w formie RRRR-MM, np. 2026-11."),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w zł"),
            PoleWejscia(
                nazwa="zrodlo", etykieta="Skąd ta kwota", podpowiedz="Źródło zapisu, np. ewidencja albo PIT."
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij wpis na liście wpisów.",
    ),
    Operacja(
        klucz="zus.zdrowotna_oswiadczenie_zapisz",
        nazwa="Oświadczenie do składki zdrowotnej",
        opis=(
            "Odpowiedź tak albo nie, od której zależy składka zdrowotna właściciela: inna działalność, "
            "jedyny tytuł, przychód poprzedniego roku, zbycie majątku i zaległości w składkach."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOswiadczenieZdrowotnej,
        wykonaj=usluga_zdrowotna_wpisy.zapisz_oswiadczenie,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(
                nazwa="kod",
                etykieta="Co oświadczono",
                nazwy=tuple((kod, NAZWY_OSWIADCZEN[kod]) for kod in KodOswiadczenia),
            ),
            PoleWejscia(nazwa="okres", etykieta="Okres", podpowiedz="Miesiąc w formie RRRR-MM, np. 2026-11."),
            PoleWejscia(nazwa="wartosc", etykieta="Odpowiedź"),
            PoleWejscia(nazwa="data_oswiadczenia", etykieta="Dzień złożenia oświadczenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij wpis na liście wpisów.",
    ),
)
