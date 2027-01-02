"""Operacje przelewu na rachunek spoza wykazu: ocena przelewu bez zapisu i oświadczenie banku. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_przelew
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_przelew import DaneRachunku, WynikWykazu, ZapiszRachunekBanku
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_WYKAZU = (
    (WynikWykazu.JEST, "Jest w wykazie"),
    (WynikWykazu.NIE_MA, "Nie ma w wykazie"),
    (WynikWykazu.NIE_SPRAWDZONO, "Nie sprawdzono"),
)
_COFNIECIE_OSWIADCZENIA = "Cofnij oświadczenie na liście wpisów."

# Bez jawnego typu mypy nie wnioskuje, że ocena i zapis różnią się wynikiem.
type OperacjaPrzelewu = (
    Operacja[DaneRachunku, Obliczenie, Never, Never] | Operacja[ZapiszRachunekBanku, Zapisane, Never, Never]
)


def _zdanie_oceny(o: Obliczenie) -> str:
    if o.ustalenie("ryzyko").wartosc is True:
        return "Możesz odpowiadać za VAT dostawcy."
    return "Nie odpowiadasz za VAT dostawcy."


OPERACJE: tuple[OperacjaPrzelewu, ...] = (
    Operacja(
        klucz="vat.przelew_ocen",
        nazwa="Oceń przelew na rachunek spoza wykazu",
        opis="Ocena ryzyka za VAT dostawcy przy przelewie na rachunek spoza wykazu. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DaneRachunku,
        wykonaj=usluga_przelew.ocen_przelew,
        pola=(
            PoleWejscia(nazwa="dostawca_czynny", etykieta="Dostawca jest czynnym podatnikiem VAT"),
            PoleWejscia(nazwa="kontrahent_przedsiebiorca", etykieta="Kontrahent jest przedsiębiorcą"),
            PoleWejscia(nazwa="wartosc_transakcji", etykieta="Wartość całej transakcji w złotych"),
            PoleWejscia(nazwa="wykaz", etykieta="Wynik wykazu na dzień zlecenia przelewu", nazwy=_NAZWY_WYKAZU),
            PoleWejscia(nazwa="mpp", etykieta="Zapłata z mechanizmem podzielonej płatności"),
            PoleWejscia(nazwa="rozlicza_nabywca", etykieta="Podatek rozlicza nabywca"),
            PoleWejscia(
                nazwa="rachunek_banku_z_informacja",
                etykieta="Bank albo SKOK podał, że to rachunek z informacją",
            ),
            PoleWejscia(nazwa="zlecenie", etykieta="Dzień zlecenia przelewu"),
            PoleWejscia(nazwa="pierwsza_zaplata", etykieta="Dzień pierwszej zapłaty na ten rachunek"),
            PoleWejscia(
                nazwa="zawiadomienie",
                etykieta="Dzień złożenia zawiadomienia ZAW-NR",
                nieobowiazkowe=True,
                podpowiedz="Puste znaczy, że zawiadomienia nie złożono",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_oceny),
    ),
    Operacja(
        klucz="vat.rachunek_banku_zapisz",
        nazwa="Zapisz oświadczenie banku o rachunku",
        opis="Bank albo SKOK podał, że rachunek jest rachunkiem z art. 117ba § 3 pkt 3 Ordynacji podatkowej",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRachunekBanku,
        wykonaj=usluga_przelew.zapisz_rachunek_banku,
        pola=(
            PoleWejscia(nazwa="rachunek", etykieta="Numer rachunku"),
            PoleWejscia(nazwa="od", etykieta="Dzień, od którego oświadczenie obowiązuje"),
            PoleWejscia(nazwa="z_informacja", etykieta="Bank albo SKOK podał, że to rachunek z art. 117ba § 3 pkt 3"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano oświadczenie o rachunku banku."),
        cofniecie=_COFNIECIE_OSWIADCZENIA,
    ),
)
