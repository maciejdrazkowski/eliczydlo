"""Operacje sprawozdania okresu: odczyt, wydruk HTML i zapis danych porównawczych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_uklad import PokazSprawozdanie, Sprawozdanie, ZapiszPorownawcze
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta, WynikPlik
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.pliki import Plik


def _zdanie_sprawozdania(sprawozdanie: Sprawozdanie) -> str:
    suma = sprawozdanie.obliczenie.kwota("suma_aktywow.biezacy").wartosc
    return f"Suma aktywów na dzień {sprawozdanie.dzien:%d.%m.%Y}: {kwota_tekst(suma)} zł."


def _zdanie_porownawcze(p: ZapiszPorownawcze) -> str:
    return f"Zapisano dane porównawcze: {len(p.pozycje)} pozycji."


_POLA_SPRAWOZDANIA = (
    PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),
    PoleWejscia(nazwa="dzien", etykieta="Dzień sprawozdania, pusty to koniec roku", nieobowiazkowe=True),
)

type OperacjaSprawozdania = (
    Operacja[PokazSprawozdanie, Sprawozdanie, Never, Never]
    | Operacja[PokazSprawozdanie, Plik, Never, Never]
    | Operacja[ZapiszPorownawcze, ZapiszPorownawcze, Never, Never]
)

OPERACJE: tuple[OperacjaSprawozdania, ...] = (
    Operacja(
        klucz="ksiegi.sprawozdanie",
        nazwa="Sprawozdanie finansowe roku",
        opis="Bilans i rachunek zysków i strat według załącznika i wariantu z polityki, na dzień albo koniec roku",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSprawozdanie,
        wykonaj=usluga.pokaz_sprawozdanie,
        pola=_POLA_SPRAWOZDANIA,
        wynik=WynikKarta(zdanie=_zdanie_sprawozdania),
        menu=Menu("Księgi", 90),
    ),
    Operacja(
        klucz="ksiegi.sprawozdanie_wydruk",
        nazwa="Wydruk sprawozdania finansowego",
        opis="Sprawozdanie do druku w HTML, z kolumną roku poprzedniego, gdy jest dostępna",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSprawozdanie,
        wykonaj=usluga.sprawozdanie_wydruk,
        pola=_POLA_SPRAWOZDANIA,
        wynik=WynikPlik(limit_bajtow=5_000_000),
    ),
    Operacja(
        klucz="ksiegi.porownawcze_zapisz",
        nazwa="Dane porównawcze sprawozdania",
        opis="Kwoty poprzedniego roku wpisane ręcznie, gdy tego roku nie ma w programie. Zapis zastępuje poprzedni zestaw",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPorownawcze,
        wykonaj=usluga.zapisz_porownawcze,
        pola=(
            PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Pozycje i kwoty",
                pozycje=(
                    PoleWejscia(nazwa="pozycja", etykieta="Kod pozycji, np. AKT.B.II.3.a.1"),
                    PoleWejscia(nazwa="kwota", etykieta="Kwota ze znakiem pozycji"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_porownawcze),
        cofniecie="Cofnięcie to ponowny zapis poprzednich kwot.",
    ),
)
