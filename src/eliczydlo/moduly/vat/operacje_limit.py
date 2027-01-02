"""Operacje limitu zwolnienia, powrotu i sprzedaży w limicie: odczyty i zapisy. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_limit
from eliczydlo.moduly.vat.dane import (
    CofnijOznaczenie,
    OznaczSprzedaz,
    PierwszaCzynnosc,
    PokazLimit,
    PokazPowrot,
    RodzajCzynnosci,
    SprzedazBezFaktur,
    SprzedazRoku,
    StanLimitu,
    StanPowrotu,
    Zapisane,
)
from eliczydlo.operacje.deklaracja import Menu, Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU: Nazwy = (
    (RodzajCzynnosci.SPRZEDAZ_KRAJOWA, "Sprzedaż krajowa"),
    (RodzajCzynnosci.SPRZEDAZ_DO_UE, "Dostawa do UE"),
    (RodzajCzynnosci.EKSPORT, "Eksport"),
    (RodzajCzynnosci.ZWOLNIONA_PRZEDMIOTOWO, "Zwolniona przedmiotowo"),
    (RodzajCzynnosci.ZWOLNIONA_NIERUCHOMOSCI_FINANSE_UBEZPIECZENIA, "Nieruchomości, finanse albo ubezpieczenia"),
    (RodzajCzynnosci.ZWOLNIONA_POMOCNICZA, "Zwolniona jako pomocnicza"),
    (RodzajCzynnosci.SRODEK_TRWALY, "Środek trwały"),
    (RodzajCzynnosci.ODLEGLOSC_POZA_KRAJEM, "Sprzedaż na odległość poza krajem"),
    (RodzajCzynnosci.IMPORT_NA_ODLEGLOSC_POZA_KRAJEM, "Import na odległość poza krajem"),
    (RodzajCzynnosci.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE, "Przemieszczenie własnych towarów do UE"),
)
_COFNIECIE_WPISU = "Wpis cofniesz przyciskiem „Cofnij wpis”."
_COFNIECIE_ODNOWIENIE = "Oznaczenie cofniesz operacją „Cofnij oznaczenie sprzedaży”."
_COFNIECIE_OZNACZENIA = "Oznacz sprzedaż jeszcze raz."


def _zdanie_limitu(s: StanLimitu) -> str:
    if s.zwolnienie:
        return f"Zwolnienie z VAT przysługuje w {s.rok} r."
    if s.dzien_utraty is None:
        return "Zwolnienie nie przysługuje."
    return f"Zwolnienie nie przysługuje od {s.dzien_utraty:%d.%m.%Y}."


def _zdanie_powrotu(s: StanPowrotu) -> str:
    # Przy jakiejkolwiek przeszkodzie powrót nie jest pewny, nawet gdy termin czekania już minął.
    if s.przeszkody:
        powody = "; ".join(s.przeszkody)
        return f"Powrót do zwolnienia nie jest pewny: {powody}" + ("" if powody.endswith(".") else ".")
    najwczesniej = s.czekanie.ustalenie("najwczesniej").wartosc
    if not isinstance(najwczesniej, type(s.czekanie.dzien)):
        raise ValueError("Najwcześniejszy powrót ma być dniem, to błąd programu.")
    if s.czekanie.ustalenie("moze_wrocic").wartosc is True:
        return "Firma może już wrócić do zwolnienia."
    return f"Firma może wrócić do zwolnienia od {najwczesniej:%d.%m.%Y}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaLimitu = (
    Operacja[PokazLimit, StanLimitu, Never, Never]
    | Operacja[PokazPowrot, StanPowrotu, Never, Never]
    | Operacja[SprzedazBezFaktur, Zapisane, Never, Never]
    | Operacja[SprzedazRoku, Zapisane, Never, Never]
    | Operacja[PierwszaCzynnosc, Zapisane, Never, Never]
    | Operacja[OznaczSprzedaz, Zapisane, Never, Never]
    | Operacja[CofnijOznaczenie, Zapisane, Never, Never]
)

OPERACJE: tuple[OperacjaLimitu, ...] = (
    Operacja(
        klucz="vat.limit",
        nazwa="Limit zwolnienia z VAT",
        opis="Czy w roku przekroczono limit zwolnienia i od kiedy. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazLimit,
        wykonaj=usluga_limit.limit_zwolnienia,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikKarta(zdanie=_zdanie_limitu),
        menu=Menu("VAT i JPK", 10),
    ),
    Operacja(
        klucz="vat.powrot",
        nazwa="Powrót do zwolnienia z VAT",
        opis="Od kiedy firma może wrócić do zwolnienia z VAT. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPowrot,
        wykonaj=usluga_limit.powrot,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień badania"),),
        wynik=WynikKarta(zdanie=_zdanie_powrotu),
    ),
    Operacja(
        klucz="vat.sprzedaz_bez_faktur_zapisz",
        nazwa="Zapisz sprzedaż bez faktur",
        opis="Sprzedaż, której nie ma w ewidencji VAT, na przykład kasa albo sprzedaż bez faktur",
        skutek=Skutek.ZAPIS,
        polecenie=SprzedazBezFaktur,
        wykonaj=usluga_limit.sprzedaz_bez_faktur_zapisz,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień sprzedaży"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj sprzedaży", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="kwota", etykieta="Kwota bez VAT"),
            PoleWejscia(
                nazwa="powiazany_zaniza",
                etykieta="Kupujący jest powiązany i cena jest niższa od rynkowej",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wartosc_rynkowa",
                etykieta="Wartość rynkowa",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano sprzedaż bez faktur."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.sprzedaz_roku_zapisz",
        nazwa="Zapisz sumę sprzedaży za rok",
        opis="Sprzedaż bez VAT za rok albo za okres od 1 stycznia, wpisana jedną kwotą",
        skutek=Skutek.ZAPIS,
        polecenie=SprzedazRoku,
        wykonaj=usluga_limit.sprzedaz_roku_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(
                nazwa="do",
                etykieta="Sprzedaż do dnia",
                nieobowiazkowe=True,
                podpowiedz="Zostaw puste, gdy podajesz sprzedaż za cały rok.",
            ),
            PoleWejscia(nazwa="kwota", etykieta="Kwota bez VAT"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano sumę sprzedaży za rok."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.rozpoczecie_zapisz",
        nazwa="Zapisz dzień pierwszej sprzedaży",
        opis="Dzień, od którego firma sprzedaje, albo oświadczenie, że sprzedawała wcześniej",
        skutek=Skutek.ZAPIS,
        polecenie=PierwszaCzynnosc,
        wykonaj=usluga_limit.rozpoczecie_zapisz,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień pierwszej sprzedaży",
                nieobowiazkowe=True,
                podpowiedz="To dzień pierwszej sprzedaży, nie dzień wpisu do CEIDG albo KRS.",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano dzień pierwszej sprzedaży."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.sprzedaz_oznacz",
        nazwa="Oznacz rodzaj sprzedaży w limicie",
        opis="Rodzaj sprzedaży, którego program sam nie ustala: czy wchodzi do limitu zwolnienia",
        skutek=Skutek.ZAPIS,
        polecenie=OznaczSprzedaz,
        wykonaj=usluga_limit.sprzedaz_oznacz,
        pola=(
            PoleWejscia(nazwa="zrodlo", etykieta="Sprzedaż"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj sprzedaży", nazwy=_NAZWY_RODZAJU),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano rodzaj sprzedaży."),
        cofniecie=_COFNIECIE_ODNOWIENIE,
    ),
    Operacja(
        klucz="vat.sprzedaz_oznaczenie_cofnij",
        nazwa="Cofnij oznaczenie sprzedaży",
        opis="Cofnięcie rodzaju sprzedaży w limicie, gdy oznaczono ją źle",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijOznaczenie,
        wykonaj=usluga_limit.sprzedaz_oznaczenie_cofnij,
        pola=(
            PoleWejscia(nazwa="oznaczenie_id", etykieta="Oznaczenie"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Cofnięto oznaczenie sprzedaży."),
        cofniecie=_COFNIECIE_OZNACZENIA,
    ),
)
