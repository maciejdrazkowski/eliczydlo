"""Operacje sprawdzania kontrahentów: wykaz VAT, VIES i lista zapytań. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.bank import usluga_sprawdzenie
from eliczydlo.moduly.bank.dane_sprawdzenie import (
    HistoriaSprawdzen,
    PokazSprawdzenia,
    RodzajSprawdzenia,
    SprawdzenieKontrahenta,
    SprawdzKontrahenta,
    SprawdzVies,
    WynikSprawdzenia,
    WynikVies,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista

_COFNIECIE_SPRAWDZENIA = "Zapis zostaje jako dowód zapytania. Możesz sprawdzić jeszcze raz."
_NAZWY_RODZAJU = (
    (RodzajSprawdzenia.STATUS_VAT, "Wykaz VAT"),
    (RodzajSprawdzenia.RACHUNEK, "Rachunek w wykazie"),
    (RodzajSprawdzenia.VIES, "VIES"),
)


def _zdanie_sprawdzenia(w: WynikSprawdzenia) -> str:
    return w.zdanie


def _zdanie_vies(w: WynikVies) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaSprawdzenia = (
    Operacja[SprawdzKontrahenta, WynikSprawdzenia, Never, Never]
    | Operacja[SprawdzVies, WynikVies, Never, Never]
    | Operacja[PokazSprawdzenia, HistoriaSprawdzen, SprawdzenieKontrahenta, Never]
)

OPERACJE_SPRAWDZENIA: tuple[OperacjaSprawdzenia, ...] = (
    Operacja(
        klucz="bank.kontrahent_sprawdz",
        nazwa="Sprawdź kontrahenta w wykazie VAT",
        opis=(
            "Sprawdza, czy kontrahent jest czynnym podatnikiem VAT i czy rachunek jest w wykazie na wskazany dzień. "
            "Niczego nie zmienia u kontrahenta, a wynik zapisuje jako dowód zapytania."
        ),
        skutek=Skutek.SIEC,
        polecenie=SprawdzKontrahenta,
        wykonaj=usluga_sprawdzenie.sprawdz_kontrahenta,
        pola=(
            PoleWejscia(nazwa="nip", etykieta="NIP kontrahenta"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień sprawdzenia"),
            PoleWejscia(nazwa="rachunek", etykieta="Rachunek kontrahenta", nieobowiazkowe=True),
            PoleWejscia(nazwa="faktura_zakupu_id", etykieta="Faktura zakupu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie_sprawdzenia,
            pola=(KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"), KolumnaWyniku(nazwa="adres", naglowek="Adres")),
        ),
        cofniecie=_COFNIECIE_SPRAWDZENIA,
    ),
    Operacja(
        klucz="bank.vies_sprawdz",
        nazwa="Sprawdź numer VAT UE w VIES",
        opis="Sprawdza, czy numer VAT UE kontrahenta jest ważny. Niczego nie zmienia u kontrahenta, a wynik zapisuje.",
        skutek=Skutek.SIEC,
        polecenie=SprawdzVies,
        wykonaj=usluga_sprawdzenie.sprawdz_vies,
        pola=(PoleWejscia(nazwa="numer", etykieta="Numer VAT UE z kodem kraju"),),
        wynik=WynikKarta(
            zdanie=_zdanie_vies,
            pola=(KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"), KolumnaWyniku(nazwa="adres", naglowek="Adres")),
        ),
        cofniecie=_COFNIECIE_SPRAWDZENIA,
    ),
    Operacja(
        klucz="bank.sprawdzenia",
        nazwa="Sprawdzenia kontrahenta",
        opis="Zapytania o kontrahenta od najnowszego: wykaz VAT, rachunek i VIES.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSprawdzenia,
        wykonaj=usluga_sprawdzenie.pokaz_sprawdzenia,
        pola=(PoleWejscia(nazwa="nip", etykieta="NIP kontrahenta"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Sprawdzenie", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="na_dzien", naglowek="Na dzień"),
                KolumnaWyniku(nazwa="rachunek", naglowek="Rachunek"),
                KolumnaWyniku(nazwa="id_zapytania", naglowek="Numer zapytania"),
                KolumnaWyniku(nazwa="blad", naglowek="Błąd"),
            ),
            pusto="Tego kontrahenta jeszcze nie sprawdzano.",
        ),
    ),
)
