"""Operacja wyceny likwidacyjnej: odczyt wyceny majątku, bez zapisu do ksiąg."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_wycena
from eliczydlo.moduly.rdzen.dane_wycena import WycenMajatek, WynikWyceny
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst


def _zdanie(w: WynikWyceny) -> str:
    czesci = [
        f"Wycena razem {wartosc_tekst(w.razem_wycena, Jednostka.ZL)}, "
        f"na kapitał z aktualizacji wyceny {wartosc_tekst(w.na_kapital_z_aktualizacji, Jednostka.ZL)}.",
    ]
    czesci.extend(w.uwagi)
    return " ".join(czesci)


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
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
