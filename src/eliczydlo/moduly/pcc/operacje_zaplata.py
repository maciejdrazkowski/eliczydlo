"""Operacje zapłaty i deklaracji PCC: polecenia, pola formularza i cofnięcia. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pcc import usluga_zaplata
from eliczydlo.moduly.pcc.dane_zaplata import (
    CofnijDeklaracjePcc,
    CofnijZaplatePcc,
    WynikZapisuPcc,
    ZapiszDeklaracjePcc,
    ZapiszZaplatePcc,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta


def _dzien_zaplaty(p: ZapiszZaplatePcc) -> date:
    return p.data


def _dzien_deklaracji(p: ZapiszDeklaracjePcc) -> date:
    return p.dzien_zlozenia


def _zdanie(w: WynikZapisuPcc) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZaplaty = (
    Operacja[ZapiszZaplatePcc, WynikZapisuPcc, Never, Never]
    | Operacja[CofnijZaplatePcc, WynikZapisuPcc, Never, Never]
    | Operacja[ZapiszDeklaracjePcc, WynikZapisuPcc, Never, Never]
    | Operacja[CofnijDeklaracjePcc, WynikZapisuPcc, Never, Never]
)

OPERACJE_ZAPLATY: tuple[OperacjaZaplaty, ...] = (
    Operacja(
        klucz="pcc.zaplata_zapisz",
        nazwa="Zapisz zapłatę",
        opis="Zapłata podatku od czynności, także częściowa i z kilku czynności naraz. Reszta i odsetki liczą się same",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZaplatePcc,
        wykonaj=usluga_zaplata.zapisz_zaplate,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień zapłaty"),
            PoleWejscia(
                nazwa="czesci",
                etykieta="Czynności, za które zapłacono",
                pozycje=(
                    PoleWejscia(nazwa="czynnosc_id", etykieta="Numer czynności"),
                    PoleWejscia(nazwa="kwota", etykieta="Kwota zapłacona w złotach z groszami"),
                ),
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, który zapłacił, tylko gdy podatek płacą wspólnicy solidarnie",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="uwagi", etykieta="Uwagi", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij zapłatę.",
        dzien=_dzien_zaplaty,
    ),
    Operacja(
        klucz="pcc.zaplata_cofnij",
        nazwa="Cofnij zapłatę",
        opis="Cofnięcie zostawia zapis w dzienniku i zdejmuje wpłatę z reszty czynności",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZaplatePcc,
        wykonaj=usluga_zaplata.cofnij_zaplate,
        pola=(
            PoleWejscia(nazwa="wplata_id", etykieta="Numer zapłaty"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz zapłatę ponownie.",
    ),
    Operacja(
        klucz="pcc.deklaracja_zlozona",
        nazwa="Oznacz deklarację jako złożoną",
        opis="Deklarację oznacza się za czynność albo za miesiąc zbiorczej deklaracji",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDeklaracjePcc,
        wykonaj=usluga_zaplata.zapisz_deklaracje,
        pola=(
            PoleWejscia(
                nazwa="czynnosc_id",
                etykieta="Numer czynności, gdy deklaracja jest za czynność",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="miesiac",
                etykieta="Miesiąc zbiorczej deklaracji RRRR-MM, gdy deklaracja jest za miesiąc",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dzien_zlozenia", etykieta="Dzień złożenia deklaracji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij oznaczenie deklaracji.",
        dzien=_dzien_deklaracji,
    ),
    Operacja(
        klucz="pcc.deklaracja_cofnij",
        nazwa="Cofnij oznaczenie deklaracji",
        opis="Cofnięcie zostawia zapis w dzienniku i przywraca deklarację do złożenia",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijDeklaracjePcc,
        wykonaj=usluga_zaplata.cofnij_deklaracje,
        pola=(
            PoleWejscia(
                nazwa="czynnosc_id",
                etykieta="Numer czynności, gdy deklaracja jest za czynność",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="miesiac",
                etykieta="Miesiąc zbiorczej deklaracji RRRR-MM, gdy deklaracja jest za miesiąc",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Oznacz deklarację ponownie.",
    ),
)
