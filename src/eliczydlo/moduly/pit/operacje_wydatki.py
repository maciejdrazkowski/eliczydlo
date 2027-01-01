"""Operacja kosztu wydatku: sprawdzenie, czy wydatek jest kosztem. Tylko odczyt, bez reguł i bez zapisu."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_wydatki
from eliczydlo.moduly.pit.dane_wydatki import RodzajWydatku, SprawdzWydatek, WynikWydatku
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU: tuple[tuple[RodzajWydatku, str], ...] = (
    (RodzajWydatku.REPREZENTACJA, "Reprezentacja, np. usługi gastronomiczne"),
    (RodzajWydatku.GRZYWNA, "Grzywna albo kara pieniężna z postępowania"),
    (RodzajWydatku.KARA_ZA_WADY_LUB_ZWLOKE, "Kara umowna za wady albo zwłokę"),
    (RodzajWydatku.KARA_UMOWNA_INNA, "Inna kara umowna, np. za odstąpienie od umowy"),
    (RodzajWydatku.FINANSOWANIE_INWESTYCJI, "Odsetki, prowizja albo różnice kursowe od pożyczki na inwestycję"),
    (RodzajWydatku.SKLADKI_OD_NAGROD_Z_ZYSKU, "Składki od nagród wypłaconych z dochodu po opodatkowaniu"),
    (RodzajWydatku.PAPIERY_WARTOSCIOWE, "Nabycie udziałów, akcji albo papierów wartościowych"),
    (RodzajWydatku.UBYTEK_AKCYZOWY, "Ubytek wyrobów akcyzowych albo akcyza od ubytku"),
)


def _dzien(p: SprawdzWydatek) -> date:
    return p.dzien


def _zdanie(w: WynikWydatku) -> str:
    return w.zdanie


OPERACJE_WYDATKI: tuple[Operacja[SprawdzWydatek, WynikWydatku, Never, Never], ...] = (
    Operacja(
        klucz="pit.wydatek_koszt",
        nazwa="Czy wydatek jest kosztem",
        opis="Sprawdza, czy wydatek jest kosztem uzyskania przychodów i w jakiej kwocie. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWydatek,
        wykonaj=usluga_wydatki.sprawdz_wydatek,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień poniesienia wydatku",
                podpowiedz="Od tego dnia zależy, która wersja przepisu obowiązuje.",
            ),
            PoleWejscia(
                nazwa="rodzaj",
                etykieta="Rodzaj wydatku",
                nazwy=_NAZWY_RODZAJU,
                podpowiedz=(
                    "Kara za zwłokę w dostawie towaru albo wykonaniu usługi to kara za wady albo zwłokę. "
                    "Program przyjmuje szerszy odczyt przepisu, więc zwykłe opóźnienie też wybierz tutaj."
                ),
            ),
            PoleWejscia(nazwa="kwota", etykieta="Kwota z dokumentu w złotych z groszami"),
            PoleWejscia(
                nazwa="inwestycja_trwa",
                etykieta="Czy inwestycja trwa w dniu naliczenia, tylko przy odsetkach od pożyczki na inwestycję",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ubytek_zwolniony_z_akcyzy",
                etykieta="Czy ubytek jest zwolniony z akcyzy, tylko przy ubytku akcyzowym",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie,
            pola=(KolumnaWyniku(nazwa="koszt", naglowek="Koszt uzyskania przychodów"),),
        ),
        dzien=_dzien,
        dostepnosc=usluga_wydatki.dostepnosc,
    ),
)
