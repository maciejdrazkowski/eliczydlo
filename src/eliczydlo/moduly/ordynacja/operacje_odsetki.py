"""Operacje odsetek za zwłokę: jedna karta do podglądu. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_odsetki as usluga
from eliczydlo.moduly.ordynacja.dane_odsetki import PoliczOdsetki, PowodBezOdsetek, RodzajStawki, WynikOdsetek
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_RODZAJU = (
    (RodzajStawki.PODSTAWOWA, "Podstawowa"),
    (RodzajStawki.OBNIZONA, "Obniżona, połowa stawki podstawowej"),
    (RodzajStawki.PODWYZSZONA, "Podwyższona, półtora raza stawki podstawowej"),
)
_NAZWY_POWODU = (
    (PowodBezOdsetek.ZABEZPIECZENIE, "Zabezpieczenie"),
    (PowodBezOdsetek.ODWOLANIE, "Odwołanie od decyzji"),
    (PowodBezOdsetek.DECYZJA_ODWOLAWCZA, "Decyzja odwoławcza"),
    (PowodBezOdsetek.ZAWIESZENIE, "Zawieszenie postępowania"),
    (PowodBezOdsetek.DECYZJA_PIERWSZEJ_INSTANCJI, "Decyzja pierwszej instancji"),
    (PowodBezOdsetek.BLAD_RACHUNKOWY, "Błąd rachunkowy"),
    (PowodBezOdsetek.COFNIECIE_UNIKANIA, "Cofnięcie unikania opodatkowania"),
    (PowodBezOdsetek.DLUGA_KONTROLA, "Długa kontrola"),
    (PowodBezOdsetek.KOREKTA_ORGANU, "Korekta organu, dni z pisma z urzędu"),
    (PowodBezOdsetek.WPLATA_PO_AKCEPTACJI, "Wpłata po akceptacji, dni z pisma z urzędu"),
    (PowodBezOdsetek.PO_PODANIU_O_UMORZENIE, "Podanie o umorzenie"),
    (PowodBezOdsetek.PO_PODANIU_O_RATY, "Podanie o raty"),
)


def _zdanie(w: WynikOdsetek) -> str:
    return f"Odsetki za zwłokę do zapłaty: {kwota_tekst(w.odsetki)} zł."


def _dzien(p: PoliczOdsetki) -> date:
    return p.zaplata


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOdsetki = Operacja[PoliczOdsetki, WynikOdsetek, Never, Never]

OPERACJE_ODSETKI: tuple[OperacjaOdsetki, ...] = (
    Operacja(
        klucz="ordynacja.odsetki",
        nazwa="Odsetki za zwłokę",
        opis="Liczy odsetki od zaległości podatkowej za dni po terminie do dnia zapłaty. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczOdsetki,
        wykonaj=usluga.wynik_polecenia,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Kwota zaległości bez odsetek, w złotych z groszami"),
            PoleWejscia(
                nazwa="termin",
                etykieta="Termin płatności",
                podpowiedz="Dzień, w którym podatek albo zaległość należało zapłacić po przesunięciu na dzień roboczy",
            ),
            PoleWejscia(nazwa="zaplata", etykieta="Dzień zapłaty", podpowiedz="Ostatni dzień zwłoki włącznie"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj stawki", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(
                nazwa="bez_odsetek",
                etykieta="Okresy bez odsetek",
                podpowiedz="Dni, za które odsetek się nie nalicza, z powodem",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia(nazwa="okres", etykieta="Okres bez odsetek"),
                    PoleWejscia(nazwa="powod", etykieta="Powód", nazwy=_NAZWY_POWODU),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien,
    ),
)
