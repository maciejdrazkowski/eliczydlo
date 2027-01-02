"""Operacja wyceny likwidacyjnej: odczyt wyceny majątku, bez zapisu do ksiąg."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_wycena
from eliczydlo.moduly.rdzen.dane_wycena import WycenMajatek, WynikWyceny
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikLista


type OperacjaWyceny = Operacja[WycenMajatek, WynikWyceny, Never, Never]

OPERACJE_WYCENA: tuple[OperacjaWyceny, ...] = (
    Operacja(
        klucz="rdzen.wycena_likwidacyjna",
        nazwa="Wycena likwidacyjna",
        opis="Wycena majątku przy likwidacji spółki z o.o. albo osoby z księgami. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=WycenMajatek,
        wykonaj=usluga_wycena.wycen_majatek,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień wyceny",
                podpowiedz="Przeddzień otwarcia likwidacji.",
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Majątek do wyceny",
                pozycje=(
                    PoleWejscia(nazwa="nazwa", etykieta="Nazwa składnika"),
                    PoleWejscia(nazwa="cena_sprzedazy_netto", etykieta="Cena sprzedaży netto w złotych z groszami"),
                    PoleWejscia(nazwa="cena_nabycia", etykieta="Cena nabycia w złotych z groszami"),
                    PoleWejscia(nazwa="umorzenie", etykieta="Umorzenie w złotych z groszami"),
                    PoleWejscia(
                        nazwa="odpisy_utraty",
                        etykieta="Odpisy z tytułu trwałej utraty wartości w złotych z groszami, 0 gdy nie ma",
                    ),
                ),
            ),
            PoleWejscia(
                nazwa="rezerwa_na_koszty",
                etykieta="Rezerwa na koszty likwidacji w złotych z groszami",
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="nazwa", naglowek="Składnik"),
                KolumnaWyniku(nazwa="wartosc_ksiegowa", naglowek="Wartość księgowa"),
                KolumnaWyniku(nazwa="wycena", naglowek="Wycena"),
                KolumnaWyniku(nazwa="roznica", naglowek="Różnica"),
                KolumnaWyniku(nazwa="wartosc_zbywcza", naglowek="Wartość zbywcza", brak="nie dotyczy"),
            ),
            pusto="Nie ma składników do wyceny.",
        ),
    ),
)
