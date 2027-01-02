"""Operacje PPK: zdarzenia umowy o prowadzenie, ich cofnięcie i stan wpłat na dzień wypłaty. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.place import usluga_ppk as usluga
from eliczydlo.moduly.place.dane_ppk import (
    CofnijZdarzeniePpk,
    DodajZdarzeniePpk,
    PokazPpk,
    RodzajZdarzeniaPpk,
    StanPpk,
    ZapisanoZdarzenie,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU = (
    (RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE, "Zawarcie umowy o prowadzenie PPK"),
    (RodzajZdarzeniaPpk.REZYGNACJA, "Rezygnacja z wpłat"),
    (RodzajZdarzeniaPpk.WNIOSEK, "Wniosek o wpłaty"),
    (RodzajZdarzeniaPpk.WYSOKOSC, "Wysokość wpłat"),
)


def _dzien_zdarzenia(p: DodajZdarzeniePpk) -> date:
    return p.dzien


def _zdanie_dodania(w: ZapisanoZdarzenie) -> str:
    return f"Zapisano zdarzenie PPK nr {w.zdarzenie_id}."


def _zdanie_cofniecia(w: ZapisanoZdarzenie) -> str:
    return f"Cofnięto zdarzenie PPK, wpis cofający ma numer {w.zdarzenie_id}."


def _zdanie_stanu(w: StanPpk) -> str:
    # Pierwsze zdanie to ustalenie reguły, a uwagi o zwrocie idą za nim.
    return " ".join((w.obliczenie.ustalenie("wplacac").opis, *w.uwagi))


type OperacjaPpk = (
    Operacja[DodajZdarzeniePpk, ZapisanoZdarzenie, Never, Never]
    | Operacja[CofnijZdarzeniePpk, ZapisanoZdarzenie, Never, Never]
    | Operacja[PokazPpk, StanPpk, Never, Never]
)

OPERACJE_PPK: tuple[OperacjaPpk, ...] = (
    Operacja(
        klucz="place.ppk_zdarzenie_dodaj",
        nazwa="Dodaj zdarzenie PPK",
        opis="Zawarcie umowy o prowadzenie PPK, rezygnację, wniosek o wpłaty albo wysokość wpłat",
        skutek=Skutek.ZAPIS,
        polecenie=DodajZdarzeniePpk,
        wykonaj=usluga.ppk_zdarzenie_dodaj,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj zdarzenia", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zawarcia albo złożenia"),
            PoleWejscia(
                nazwa="podstawowa",
                etykieta="Wpłata podstawowa uczestnika, tylko przy wysokości",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dodatkowa_uczestnika",
                etykieta="Wpłata dodatkowa uczestnika, tylko przy wysokości",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dodatkowa_pracodawcy",
                etykieta="Wpłata dodatkowa pracodawcy, tylko przy wysokości",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Cofnij zdarzenie na liście.",
        dzien=_dzien_zdarzenia,
    ),
    Operacja(
        klucz="place.ppk_zdarzenie_cofnij",
        nazwa="Cofnij zdarzenie PPK",
        opis="Cofa zdarzenie PPK wpisem z powodem. Wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZdarzeniePpk,
        wykonaj=usluga.ppk_zdarzenie_cofnij,
        pola=(
            PoleWejscia(nazwa="zdarzenie_id", etykieta="Numer zdarzenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Dodaj zdarzenie jeszcze raz.",
    ),
    Operacja(
        klucz="place.ppk_stan",
        nazwa="Stan PPK na dzień wypłaty",
        opis="Czy wpłacać do PPK za wypłatę i dlaczego. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPpk,
        wykonaj=usluga.ppk_stan,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="wyplata", etykieta="Dzień wypłaty"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_stanu),
    ),
)
