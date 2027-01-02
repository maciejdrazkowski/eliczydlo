"""Operacje małego podatnika i metody kasowej VAT: odczyty limitu i obowiązku oraz zapis sprzedaży brutto.

Żadnych reguł, SQL ani sieci.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_kasowa
from eliczydlo.moduly.vat.dane import (
    RodzajMalego,
    SprawdzKasowa,
    SprawdzMalego,
    ZapiszSprzedazBrutto,
    Zapisane,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU: Nazwy = (
    (RodzajMalego.SPRZEDAZ, "Sprzedaż towarów i usług"),
    (RodzajMalego.PROWIZJE, "Prowizje pośrednika albo zarządzającego"),
)
_POLA_WPLATY = (
    PoleWejscia(nazwa="id", etykieta="Numer wpłaty"),
    PoleWejscia(nazwa="dzien", etykieta="Dzień wpłaty"),
    PoleWejscia(nazwa="kwota", etykieta="Kwota wpłaty brutto"),
)
_COFNIECIE_WPISU = "Wpis cofniesz przyciskiem „Cofnij wpis”."


def _zdanie_malego(o: Obliczenie) -> str:
    limit = kwota_tekst(o.kwota("limit_zl").wartosc)
    if o.ustalenie("maly_podatnik").wartosc is True:
        return f"Firma jest małym podatnikiem. Limit: {limit} zł."
    return f"Firma nie jest małym podatnikiem. Limit: {limit} zł."


def _zdanie_obowiazku(o: Obliczenie) -> str:
    return f"Obowiązek z wpłat: {kwota_tekst(o.kwota('razem').wartosc)} zł."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaKasowej = (
    Operacja[SprawdzMalego, Obliczenie, Never, Never]
    | Operacja[SprawdzKasowa, Obliczenie, Never, Never]
    | Operacja[ZapiszSprzedazBrutto, Zapisane, Never, Never]
)

OPERACJE: tuple[OperacjaKasowej, ...] = (
    Operacja(
        klucz="vat.maly_podatnik",
        nazwa="Sprawdź małego podatnika VAT",
        opis="Czy firma jest małym podatnikiem w roku, z limitem według kursu euro. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzMalego,
        wykonaj=usluga_kasowa.maly_podatnik,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj sprzedaży", nazwy=_NAZWY_RODZAJU),
        ),
        wynik=WynikKarta(zdanie=_zdanie_malego),
    ),
    Operacja(
        klucz="vat.kasowa_obowiazek",
        nazwa="Sprawdź obowiązek przy metodzie kasowej",
        opis="Dzień powstania obowiązku VAT z wpłat przy metodzie kasowej. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzKasowa,
        wykonaj=usluga_kasowa.kasowa_obowiazek,
        pola=(
            PoleWejscia(nazwa="wydanie", etykieta="Dzień wydania towaru albo wykonania usługi"),
            PoleWejscia(
                nazwa="nabywca_nip",
                etykieta="NIP nabywcy",
                nieobowiazkowe=True,
                podpowiedz="Puste znaczy nabywcę bez NIP",
            ),
            PoleWejscia(nazwa="brutto", etykieta="Kwota brutto"),
            PoleWejscia(nazwa="wplaty", etykieta="Wpłaty", pozycje=_POLA_WPLATY),
            PoleWejscia(nazwa="dzien", etykieta="Dzień, na który liczymy obowiązek"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_obowiazku),
    ),
    Operacja(
        klucz="vat.sprzedaz_brutto_zapisz",
        nazwa="Zapisz sprzedaż brutto za rok",
        opis="Sprzedaż z VAT za rok, z której liczy się limit małego podatnika. Zero jest poprawnym wpisem",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszSprzedazBrutto,
        wykonaj=usluga_kasowa.zapisz_sprzedaz_brutto,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok sprzedaży"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj sprzedaży", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="kwota", etykieta="Sprzedaż brutto za rok"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano sprzedaż brutto za rok."),
        cofniecie=_COFNIECIE_WPISU,
    ),
)
