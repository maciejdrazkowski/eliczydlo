"""Operacje pojazdów VAT: lista, zapis kartoteki, VAT-26, zmiana przeznaczenia i podgląd korekty. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_pojazd as usluga
from eliczydlo.moduly.vat.dane_pojazd import (
    PodstawaPelnego,
    PojazdNaDzien,
    PolecenieDnia,
    ListaPojazdow,
    PolecenieKorekty,
    WycofajPojazd,
    WycofajZmiane,
    WynikZapisuPojazdu,
    Zmiana,
    ZapiszPojazd,
    ZapiszVat26,
    ZmienPrzeznaczenie,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_PODSTAWY = (
    (PodstawaPelnego.BRAK, "Brak podstawy, 50 %"),
    (PodstawaPelnego.EWIDENCJA, "Ewidencja przebiegu pojazdu"),
    (PodstawaPelnego.KONSTRUKCJA, "Konstrukcja wyklucza użytek prywatny"),
    (PodstawaPelnego.DZIESIEC_OSOB, "Przewóz co najmniej 10 osób"),
    (PodstawaPelnego.ODPRZEDAZ_NAJEM, "Odprzedaż albo najem"),
)
_NAZWY_ZMIANY = (
    (Zmiana.NA_MIESZANE, "Powrót do użytku mieszanego"),
    (Zmiana.NA_FIRMOWE, "Użytek wyłącznie firmowy"),
    (Zmiana.SPRZEDAZ, "Sprzedaż pojazdu"),
)

_POLA_DNIA = (PoleWejscia(nazwa="dzien", etykieta="Dzień, na który pokazać samochody"),)

_POLA_ZAPISU = (
    PoleWejscia(nazwa="nr_rejestracyjny", etykieta="Numer rejestracyjny"),
    PoleWejscia(nazwa="nazwa", etykieta="Marka i model"),
    PoleWejscia(nazwa="prywatny", etykieta="Pojazd jest też używany prywatnie"),
    PoleWejscia(nazwa="podstawa", etykieta="Podstawa pełnego odliczenia", nazwy=_NAZWY_PODSTAWY),
    PoleWejscia(
        nazwa="pierwszy_wydatek",
        etykieta="Dzień pierwszego wydatku na pojazd",
        podpowiedz="Wpisz datę pierwszej faktury za pojazd.",
        nieobowiazkowe=True,
    ),
)

_POLA_VAT26 = (
    PoleWejscia(nazwa="pojazd_id", etykieta="Pojazd"),
    PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia VAT-26"),
)

_POLA_ZMIANY = (
    PoleWejscia(nazwa="pojazd_id", etykieta="Pojazd"),
    PoleWejscia(nazwa="zmiana", etykieta="Zmiana przeznaczenia", nazwy=_NAZWY_ZMIANY),
    PoleWejscia(nazwa="dzien", etykieta="Dzień zmiany"),
    PoleWejscia(nazwa="wartosc_poczatkowa", etykieta="Wartość początkowa pojazdu"),
)

_POLA_WYCOFANIA = (PoleWejscia(nazwa="pojazd_id", etykieta="Pojazd"),)

_POLA_COFNIECIA_ZMIANY = (
    PoleWejscia(nazwa="zmiana_id", etykieta="Numer zmiany przeznaczenia"),
    PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
)

_POLA_KOREKTY = (
    PoleWejscia(nazwa="zmiana", etykieta="Zmiana przeznaczenia", nazwy=_NAZWY_ZMIANY),
    PoleWejscia(nazwa="podatek", etykieta="Podatek naliczony z zakupu"),
    PoleWejscia(nazwa="wartosc_poczatkowa", etykieta="Wartość początkowa pojazdu"),
    PoleWejscia(nazwa="miesiac_nabycia", etykieta="Miesiąc nabycia"),
    PoleWejscia(nazwa="miesiac_zmiany", etykieta="Miesiąc zmiany"),
    PoleWejscia(nazwa="udzial_przed", etykieta="Udział przed zmianą, np. 0,5"),
    PoleWejscia(nazwa="proporcja", etykieta="Proporcja z odliczenia, 1 gdy pełna"),
)

def _pojazdy(k: Kontekst, p: PolecenieDnia) -> ListaPojazdow:
    return ListaPojazdow(wiersze=usluga.pojazdy(k, p.dzien))


def _zapisz_pojazd(k: Kontekst, p: ZapiszPojazd) -> WynikZapisuPojazdu:
    numer = usluga.zapisz_pojazd(k, p)
    return WynikZapisuPojazdu(id=numer, zdanie=f"Zapisano pojazd {p.nr_rejestracyjny}.")


def _wycofaj_pojazd(k: Kontekst, p: WycofajPojazd) -> WynikZapisuPojazdu:
    usluga.wycofaj_pojazd(k, p)
    return WynikZapisuPojazdu(id=p.pojazd_id, zdanie="Wycofano samochód. Jego numer rejestracyjny jest wolny.")


def _cofnij_zmiane(k: Kontekst, p: WycofajZmiane) -> WynikZapisuPojazdu:
    usluga.cofnij_zmiane(k, p)
    return WynikZapisuPojazdu(id=p.zmiana_id, zdanie="Cofnięto zmianę przeznaczenia i korektę K_44.")


def _zapisz_vat26(k: Kontekst, p: ZapiszVat26) -> WynikZapisuPojazdu:
    spozniony = usluga.zapisz_vat26(k, p)
    zdanie = "Zapisano dzień złożenia VAT-26."
    if spozniony:
        # Spóźniona informacja nie wyłącza odliczenia, ale przy zmianie od razu proponuje użytek firmowy od miesiąca złożenia.
        zdanie += " Złożono po terminie: można zmienić przeznaczenie na firmowe od miesiąca złożenia (art. 90b ust. 3)."
    return WynikZapisuPojazdu(id=p.pojazd_id, zdanie=zdanie)


def _zmien(k: Kontekst, p: ZmienPrzeznaczenie) -> WynikZapisuPojazdu:
    numer = usluga.zmien_przeznaczenie(k, p)
    return WynikZapisuPojazdu(id=numer, zdanie="Zapisano zmianę przeznaczenia pojazdu i korektę K_44.")


def _policz_korekte(k: Kontekst, p: PolecenieKorekty) -> Obliczenie:
    return usluga.policz_korekte_pojazdu(k, p.dane())


def _zdanie_korekty(o: Obliczenie) -> str:
    return f"Korekta: {wartosc_tekst(o.kwota('korekta').wartosc, Jednostka.ZL)}."


def _zdanie_zapisu(w: WynikZapisuPojazdu) -> str:
    return w.zdanie


def _lista_kolumny() -> tuple[KolumnaWyniku[PojazdNaDzien], ...]:
    return (
        KolumnaWyniku(nazwa="id", naglowek="Numer"),
        KolumnaWyniku(nazwa="nazwa", naglowek="Samochód"),
        KolumnaWyniku(nazwa="nr_rejestracyjny", naglowek="Numer rejestracyjny"),
        KolumnaWyniku(nazwa="podstawa", naglowek="Podstawa", nazwy=_NAZWY_PODSTAWY),
        KolumnaWyniku(nazwa="udzial", naglowek="Część VAT do odliczenia"),
    )


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPojazdu = (
    Operacja[PolecenieDnia, ListaPojazdow, PojazdNaDzien, Never]
    | Operacja[ZapiszPojazd, WynikZapisuPojazdu, Never, Never]
    | Operacja[ZapiszVat26, WynikZapisuPojazdu, Never, Never]
    | Operacja[ZmienPrzeznaczenie, WynikZapisuPojazdu, Never, Never]
    | Operacja[WycofajPojazd, WynikZapisuPojazdu, Never, Never]
    | Operacja[WycofajZmiane, WynikZapisuPojazdu, Never, Never]
    | Operacja[PolecenieKorekty, Obliczenie, Never, Never]
)

OPERACJE: tuple[OperacjaPojazdu, ...] = (
    Operacja(
        klucz="vat.pojazdy",
        nazwa="Samochody i udział VAT",
        opis="Pokazuje samochody niewycofane i część VAT do odliczenia na wybrany dzień.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieDnia,
        wykonaj=_pojazdy,
        pola=_POLA_DNIA,
        wynik=WynikLista(
            kolumny=_lista_kolumny(),
            pusto="Nie ma samochodów w ewidencji VAT.",
            dodaj="vat.pojazd_zapisz",
        ),
    ),
    Operacja(
        klucz="vat.pojazd_zapisz",
        nazwa="Zapisz pojazd",
        opis="Zapisuje samochód z numerem rejestracyjnym i podstawą pełnego odliczenia. Jeden numer ma jeden czynny wiersz.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPojazd,
        wykonaj=_zapisz_pojazd,
        pola=_POLA_ZAPISU,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj samochód operacją vat.pojazd_wycofaj. Zapisany zakup zostaje w ewidencji.",
        cofa_operacja=CofaOperacja(operacja="vat.pojazd_wycofaj", pole_polecenia="pojazd_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="vat.pojazd_wycofaj",
        nazwa="Wycofaj pojazd",
        opis="Wycofuje samochód z ewidencji. Numer rejestracyjny jest wolny, zakup i korekty zostają.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPojazd,
        wykonaj=_wycofaj_pojazd,
        pola=_POLA_WYCOFANIA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz samochód ponownie operacją vat.pojazd_zapisz.",
    ),
    Operacja(
        klucz="vat.pojazd_vat26_zapisz",
        nazwa="Zapisz dzień złożenia VAT-26",
        opis="Zapisuje dzień złożenia informacji VAT-26 o pojeździe. Spóźnione złożenie dostaje uwagę o zmianie od miesiąca złożenia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszVat26,
        wykonaj=_zapisz_vat26,
        pola=_POLA_VAT26,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz właściwy dzień.",
    ),
    Operacja(
        klucz="vat.pojazd_zmiana",
        nazwa="Zmień przeznaczenie pojazdu",
        opis="Zapisuje zmianę przeznaczenia pojazdu i korektę podatku naliczonego w K_44, w jednej transakcji.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienPrzeznaczenie,
        wykonaj=_zmien,
        pola=_POLA_ZMIANY,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij zmianę operacją vat.pojazd_zmiana_wycofaj.",
        cofa_operacja=CofaOperacja(operacja="vat.pojazd_zmiana_wycofaj", pole_polecenia="zmiana_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="vat.pojazd_zmiana_wycofaj",
        nazwa="Cofnij zmianę przeznaczenia pojazdu",
        opis="Cofa ostatnią czynną zmianę przeznaczenia i jej korektę K_44 w jednej transakcji. Zmiana zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZmiane,
        wykonaj=_cofnij_zmiane,
        pola=_POLA_COFNIECIA_ZMIANY,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zmień przeznaczenie pojazdu operacją vat.pojazd_zmiana.",
    ),
    Operacja(
        klucz="vat.korekta_pojazdu_policz",
        nazwa="Policz korektę pojazdu",
        opis="Liczy korektę podatku po zmianie przeznaczenia bez zapisu. Wynik jest taki, jaki zapisze zmiana.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieKorekty,
        wykonaj=_policz_korekte,
        pola=_POLA_KOREKTY,
        wynik=WynikKarta(zdanie=_zdanie_korekty),
    ),
)
