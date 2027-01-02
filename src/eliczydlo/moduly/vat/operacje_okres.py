"""Operacje okresu rozliczeniowego VAT: pokaz okresu kwartału i zapisy zawiadomienia, zdarzeń i załącznika 15.

Żadnych reguł, SQL ani sieci.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_okres
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_okres import (
    PokazOkres,
    ZapiszZal15,
    ZapiszZal15Brak,
    ZapiszZawiadomienie,
    ZapiszZdarzenie,
    ZdarzenieKwartalu,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_ZDARZENIA: Nazwy = (
    (ZdarzenieKwartalu.NARUSZENIE_PLATNOSCI, "Naruszenie obowiązku płatności kartą"),
    (ZdarzenieKwartalu.UTRATA_PRAWA, "Utrata prawa do kwartalnych deklaracji"),
)
_COFNIECIE_WPISU = "Wpis cofniesz przyciskiem „Cofnij wpis”."


def _zdanie_okresu(o: Obliczenie) -> str:
    return f"{o.ustalenie('okres').opis} {o.ustalenie('powod').opis}"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaOkresu = (
    Operacja[PokazOkres, Obliczenie, Never, Never]
    | Operacja[ZapiszZawiadomienie, Zapisane, Never, Never]
    | Operacja[ZapiszZdarzenie, Zapisane, Never, Never]
    | Operacja[ZapiszZal15, Zapisane, Never, Never]
    | Operacja[ZapiszZal15Brak, Zapisane, Never, Never]
)

OPERACJE: tuple[OperacjaOkresu, ...] = (
    Operacja(
        klucz="vat.okres_pokaz",
        nazwa="Pokaż okres rozliczeniowy VAT",
        opis="Czy za kwartał firma składa deklaracje co miesiąc czy co kwartał i dlaczego. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOkres,
        wykonaj=usluga_okres.pokaz_okres,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="kwartal", etykieta="Kwartał (1 do 4)"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_okresu),
    ),
    Operacja(
        klucz="vat.kwartal_zawiadom",
        nazwa="Zapisz zawiadomienie o kwartalnych deklaracjach",
        opis="Dzień, w którym złożono zawiadomienie o rozliczaniu kwartalnym",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZawiadomienie,
        wykonaj=usluga_okres.zapisz_zawiadomienie,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="kwartal", etykieta="Kwartał (1 do 4)"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia zawiadomienia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano zawiadomienie o kwartalnych deklaracjach."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.kwartal_zdarzenie",
        nazwa="Zapisz zdarzenie wpływające na kwartalne deklaracje",
        opis="Naruszenie obowiązku płatności kartą albo utrata prawa do kwartalnych deklaracji",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZdarzenie,
        wykonaj=usluga_okres.zapisz_zdarzenie,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Zdarzenie", nazwy=_NAZWY_ZDARZENIA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano zdarzenie wpływające na kwartalne deklaracje."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.zal15_zapisz",
        nazwa="Zapisz sprzedaż z załącznika nr 15",
        opis="Sprzedaż towarów z załącznika nr 15 w miesiącu, także zero",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZal15,
        wykonaj=usluga_okres.zapisz_zal15,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc (1 do 12)"),
            PoleWejscia(nazwa="netto", etykieta="Sprzedaż netto towarów z załącznika nr 15"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano sprzedaż z załącznika nr 15."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.zal15_brak",
        nazwa="Zapisz brak sprzedaży z załącznika nr 15",
        opis="Firma nie sprzedawała towarów z załącznika nr 15 w podanych miesiącach",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZal15Brak,
        wykonaj=usluga_okres.zapisz_zal15_brak,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Pierwszy miesiąc"),
            PoleWejscia(nazwa="do", etykieta="Ostatni miesiąc"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano brak sprzedaży z załącznika nr 15."),
        cofniecie=_COFNIECIE_WPISU,
    ),
)
