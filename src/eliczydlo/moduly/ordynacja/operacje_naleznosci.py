"""Operacje należności: odsetki ustawowe, odsetki stałe i koszty egzekucji. Tylko odczyt, bez zapisu i bez sieci."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_naleznosci as usluga
from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import WplataDluznika
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class PoliczOdsetkiUstawowe:
    kwota: Decimal
    od: date
    do: date
    wplaty: tuple[WplataDluznika, ...] = ()


@dataclass(frozen=True, slots=True)
class PoliczOdsetkiStale:
    kwota: Decimal
    stopa: Decimal
    od: date
    do: date


@dataclass(frozen=True, slots=True)
class WynikOdsetekNaleznosci:
    odsetki: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikKosztowEgzekucji:
    oplata_manipulacyjna: Decimal
    oplata_egzekucyjna: Decimal
    razem: Decimal
    uwagi: tuple[str, ...]


def _uwagi(ob: Obliczenie) -> tuple[str, ...]:
    # Uwagi są ustaleniami z tekstem, a daty i flagi innych ustaleń nie trafiają do zdania.
    return tuple(
        ustalenie.wartosc
        for ustalenie in ob.ustalenia
        if ustalenie.klucz.startswith("uwaga.") and isinstance(ustalenie.wartosc, str)
    )


def _odsetki_ustawowe(k: Kontekst, p: PoliczOdsetkiUstawowe) -> WynikOdsetekNaleznosci:
    ob = usluga.odsetki_ustawowe(k, p.kwota, p.od, p.do, p.wplaty)
    return WynikOdsetekNaleznosci(odsetki=ob.kwota("odsetki").wartosc, uwagi=_uwagi(ob))


def _odsetki_stale(k: Kontekst, p: PoliczOdsetkiStale) -> WynikOdsetekNaleznosci:
    ob = usluga.odsetki_stale(k, p.kwota, p.stopa, Okres(p.od, p.do))
    return WynikOdsetekNaleznosci(odsetki=ob.kwota("odsetki").wartosc, uwagi=_uwagi(ob))


def _kwota_zl(wartosc: Decimal) -> Decimal:
    # Kwota w złotych ma grosze według typu, a nie liczbę miejsc z mnożenia stawki. Gdy ułamka grosza nie ma,
    # zapis idzie do groszy; gdy jest, kwota zostaje dokładna, bo przepis nie podaje zasad zaokrąglania.
    grosze = wartosc.quantize(Decimal("0.01"))
    return grosze if grosze == wartosc else wartosc


def _koszty_egzekucji(k: Kontekst, p: DaneEgzekucji) -> WynikKosztowEgzekucji:
    ob = usluga.koszty_egzekucji(k, p)
    return WynikKosztowEgzekucji(
        oplata_manipulacyjna=_kwota_zl(ob.kwota("oplata_manipulacyjna").wartosc),
        oplata_egzekucyjna=_kwota_zl(ob.kwota("oplata_egzekucyjna").wartosc),
        razem=_kwota_zl(ob.kwota("razem").wartosc),
        uwagi=_uwagi(ob),
    )


def _dzien_poczatku(p: PoliczOdsetkiUstawowe | PoliczOdsetkiStale) -> date:
    return p.od


def _dzien_egzekucji(p: DaneEgzekucji) -> date:
    return p.dzien


def _zdanie_ustawowe(w: WynikOdsetekNaleznosci) -> str:
    return " ".join((f"Odsetki ustawowe za opóźnienie: {kwota_tekst(w.odsetki)} zł.", *w.uwagi))


def _zdanie_stale(w: WynikOdsetekNaleznosci) -> str:
    return " ".join((f"Odsetki stałe: {kwota_tekst(w.odsetki)} zł.", *w.uwagi))


def _zdanie_egzekucji(w: WynikKosztowEgzekucji) -> str:
    czesci = [
        f"Koszty egzekucji razem: {kwota_tekst(w.razem)} zł, "
        f"w tym opłata manipulacyjna {kwota_tekst(w.oplata_manipulacyjna)} zł "
        f"i opłata egzekucyjna {kwota_tekst(w.oplata_egzekucyjna)} zł.",
    ]
    czesci.extend(w.uwagi)
    return " ".join(czesci)


# Bez jawnego typu mypy nie wnioskuje typu tuple, którego operacje mają różne polecenia i wyniki.
type OperacjaNaleznosci = (
    Operacja[PoliczOdsetkiUstawowe, WynikOdsetekNaleznosci, Never, Never]
    | Operacja[PoliczOdsetkiStale, WynikOdsetekNaleznosci, Never, Never]
    | Operacja[DaneEgzekucji, WynikKosztowEgzekucji, Never, Never]
)

OPERACJE_NALEZNOSCI: tuple[OperacjaNaleznosci, ...] = (
    Operacja(
        klucz="ordynacja.odsetki_ustawowe",
        nazwa="Odsetki ustawowe za opóźnienie",
        opis="Liczy odsetki ustawowe od należności za dni opóźnienia, z wpłatami dłużnika. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczOdsetkiUstawowe,
        wykonaj=_odsetki_ustawowe,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Kwota należności bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień opóźnienia"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień opóźnienia, włącznie"),
            PoleWejscia(
                nazwa="wplaty",
                etykieta="Wpłaty dłużnika",
                podpowiedz="Wpłaty z datą i kwotą, albo nic",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia(nazwa="dzien", etykieta="Dzień wpłaty"),
                    PoleWejscia(nazwa="kwota", etykieta="Kwota wpłaty w złotych z groszami"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ustawowe),
        dzien=_dzien_poczatku,
    ),
    Operacja(
        klucz="ordynacja.odsetki_stale",
        nazwa="Odsetki stałe",
        opis="Liczy odsetki od kwoty po jednej stopie za podany okres. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczOdsetkiStale,
        wykonaj=_odsetki_stale,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Kwota należności w złotych z groszami"),
            PoleWejscia(nazwa="stopa", etykieta="Roczna stopa odsetek jako ułamek", podpowiedz="Na przykład 0,10 dla 10 %"),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień okresu"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień okresu, włącznie"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_stale),
        dzien=_dzien_poczatku,
    ),
    Operacja(
        klucz="ordynacja.koszty_egzekucji",
        nazwa="Koszty egzekucji",
        opis="Liczy opłatę manipulacyjną i opłatę egzekucyjną od należności. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneEgzekucji,
        wykonaj=_koszty_egzekucji,
        pola=(
            PoleWejscia(nazwa="naleznosc", etykieta="Należność główna w złotych z groszami"),
            PoleWejscia(nazwa="odsetki", etykieta="Odsetki na dzień wyegzekwowania albo zapłaty"),
            PoleWejscia(nazwa="upomnienie", etykieta="Koszty upomnienia w złotych z groszami"),
            PoleWejscia(nazwa="dobrowolnie", etykieta="Dłużnik zapłacił sam po wszczęciu egzekucji"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wyegzekwowania albo zapłaty"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_egzekucji),
        dzien=_dzien_egzekucji,
    ),
)
