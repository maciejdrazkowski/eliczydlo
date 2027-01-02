"""Operacje walut: kurs operacji (odczyt), wycena pozycji na dzień bilansowy i cofnięcie wyceny.

Żadnych reguł ani SQL tutaj. Formularz zbiera pola, a usługa je sprawdza i liczy.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_waluty import (
    CofnijWycene,
    PytanieKursuOperacji,
    RodzajOperacjiWalutowej,
    WycenWaluty,
    WynikWycenyWalut,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU = (
    (RodzajOperacjiWalutowej.KUPNO_SPRZEDAZ_WALUT, "Kupno lub sprzedaż waluty"),
    (RodzajOperacjiWalutowej.ZAPLATA, "Zapłata należności lub zobowiązania"),
    (RodzajOperacjiWalutowej.POZOSTALA, "Pozostała operacja"),
)

_POZYCJE_RACHUNKOW = (
    PoleWejscia(nazwa="konto", etykieta="Numer konta rachunku walutowego"),
    PoleWejscia(nazwa="waluta", etykieta="Waluta rachunku"),
    PoleWejscia(nazwa="kwota_waluty", etykieta="Saldo w walucie na dzień bilansowy"),
)


def _zdanie_kursu(w: Obliczenie) -> str:
    return f"Kwota w złotych: {kwota_tekst(w.kwota('wartosc').wartosc)}."


def _zdanie_wycen(w: WynikWycenyWalut) -> str:
    return (
        f"Wyceniono pozycji: {w.wycenione}, bez różnicy: {w.bez_roznicy}. "
        f"Przychody finansowe {kwota_tekst(w.przychody)}, koszty finansowe {kwota_tekst(w.koszty)}."
    )


def _zdanie_cofniecia(_: None) -> str:
    return "Cofnięto wycenę. Dekrety zostają w dzienniku jako storna."


type OperacjaWalut = (
    Operacja[PytanieKursuOperacji, Obliczenie, Never, Never]
    | Operacja[WycenWaluty, WynikWycenyWalut, Never, Never]
    | Operacja[CofnijWycene, None, Never, Never]
)

OPERACJE: tuple[OperacjaWalut, ...] = (
    Operacja(
        klucz="ksiegi.kurs_operacji",
        nazwa="Kurs operacji walutowej",
        opis="Kwota w złotych operacji w walucie obcej po kursie z transakcji albo po średnim kursie NBP sprzed dnia operacji",
        skutek=Skutek.ODCZYT,
        polecenie=PytanieKursuOperacji,
        wykonaj=usluga.kurs_operacji,
        pola=(
            PoleWejscia(nazwa="waluta", etykieta="Waluta, np. EUR"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj operacji", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="dzien_operacji", etykieta="Dzień operacji"),
            PoleWejscia(nazwa="kwota_waluty", etykieta="Kwota w walucie"),
            PoleWejscia(nazwa="kurs_zastosowany", etykieta="Kurs z potwierdzenia banku", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kursu),
        dzien=lambda p: p.dzien_operacji,
    ),
    Operacja(
        klucz="ksiegi.waluty_wycen",
        nazwa="Wycena walut na dzień bilansowy",
        opis="Wycenia należności, zobowiązania i rachunki walutowe średnim kursem NBP na koniec roku i zapisuje dekrety z odwróceniem",
        skutek=Skutek.ZAPIS,
        polecenie=WycenWaluty,
        wykonaj=usluga.wycen_waluty,
        pola=(
            PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),
            PoleWejscia(nazwa="konto_przychodow", etykieta="Konto przychodów z wyceny"),
            PoleWejscia(nazwa="konto_kosztow", etykieta="Konto kosztów z wyceny"),
            PoleWejscia(nazwa="rachunki", etykieta="Rachunki walutowe", pozycje=_POZYCJE_RACHUNKOW),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycen),
        cofniecie="Cofnij wycenę pozycji.",
    ),
    Operacja(
        klucz="ksiegi.waluty_wycene_cofnij",
        nazwa="Cofnij wycenę walut",
        opis="Stornuje dekrety wyceny i odwrócenia i zamyka wiersz wyceny. Powód jest obowiązkowy",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWycene,
        wykonaj=usluga.cofnij_wycene,
        pola=(
            PoleWejscia(nazwa="wycena_id", etykieta="Wycena"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Wycenę zapisz ponownie.",
    ),
)
