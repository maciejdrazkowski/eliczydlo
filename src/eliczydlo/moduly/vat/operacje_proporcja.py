"""Operacje proporcji VAT: policzenie bez zapisu i zapis za rok. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_proporcja as usluga
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, PolecenieProporcji, RodzajProporcji, WynikZapisuProporcji
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU = ((RodzajProporcji.SPRZEDAZ, "Sprzedaż"), (RodzajProporcji.DZIALALNOSC, "Działalność"))
_NAZWY_CELU = (
    (CelProporcji.WSTEPNA, "Wstępna, z danych roku poprzedniego"),
    (CelProporcji.ZAKONCZONY_ROK, "Za zakończony rok, z danych tego roku"),
)

_POLA = (
    PoleWejscia(nazwa="rok", etykieta="Rok, za który liczy się proporcja"),
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj proporcji", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(nazwa="cel", etykieta="Cel proporcji", nazwy=_NAZWY_CELU),
    PoleWejscia(nazwa="licznik", etykieta="Licznik: obrót z prawem do odliczenia albo wybrana miara"),
    PoleWejscia(nazwa="mianownik", etykieta="Mianownik: cały obrót albo cała miara"),
    PoleWejscia(nazwa="niereprezentatywna", etykieta="Czy dane roku poprzedniego są niereprezentatywne"),
    PoleWejscia(
        nazwa="szacunkowa",
        etykieta="Proporcja szacunkowa jako ułamek, np. 0,75; tylko przy szacunku",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="uproszczenie", etykieta="Czy stosować uproszczenie z art. 90 ust. 10"),
    PoleWejscia(
        nazwa="nieodliczony_rok",
        etykieta="Podatek naliczony niepodlegający odliczeniu w skali roku, tylko przy uproszczeniu",
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="pierwsze_zastosowanie",
        etykieta="Dzień pierwszego zastosowania proporcji szacunkowej",
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="przeslanie_jpk",
        etykieta="Dzień przesłania ewidencji, jeżeli jest znany",
        nieobowiazkowe=True,
    ),
)


def _policz(k: Kontekst, p: PolecenieProporcji) -> Obliczenie:
    # Podgląd liczy dokładnie to, co zapis zapisze, czyli dzień ostatniego czynnego dnia roku.
    return usluga.proporcja(k, p.dane(), usluga.ostatni_dzien_czynnej(k, p.rok))


def _zapisz(k: Kontekst, p: PolecenieProporcji) -> WynikZapisuProporcji:
    numer = usluga.zapisz_proporcje(k, p.rok, p.dane())
    return WynikZapisuProporcji(id=numer, zdanie=f"Zapisano proporcję za {p.rok}.")


def _zdanie_policz(o: Obliczenie) -> str:
    return f"Proporcja: {wartosc_tekst(o.kwota('proporcja').wartosc, Jednostka.ULAMEK)}."


def _zdanie_zapisu(w: WynikZapisuProporcji) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje, że podgląd i zapis różnią się wynikiem.
type OperacjaProporcji = (
    Operacja[PolecenieProporcji, Obliczenie, Never, Never]
    | Operacja[PolecenieProporcji, WynikZapisuProporcji, Never, Never]
)

OPERACJE: tuple[OperacjaProporcji, ...] = (
    Operacja(
        klucz="vat.proporcja_policz",
        nazwa="Policz proporcję",
        opis="Liczy proporcję za rok bez zapisu. Wynik jest taki, jaki zapisze zapis",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieProporcji,
        wykonaj=_policz,
        pola=_POLA,
        wynik=WynikKarta(zdanie=_zdanie_policz),
    ),
    Operacja(
        klucz="vat.proporcja_zapisz",
        nazwa="Zapisz proporcję",
        opis="Zapisuje proporcję za rok. Przy kolejnym zapisie liczy się ostatni",
        skutek=Skutek.ZAPIS,
        polecenie=PolecenieProporcji,
        wykonaj=_zapisz,
        pola=_POLA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz proporcję ponownie, liczy się ostatnia.",
    ),
)
