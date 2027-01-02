"""Operacje kwot dodatkowych zeznania: zapis i cofnięcie wpisu oraz lista kwot roku."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_kwoty_zeznania
from eliczydlo.moduly.pit.dane_kwoty_zeznania import (
    CofnijKwoteZeznania,
    KwotaZeznania,
    ListaKwotZeznania,
    PokazKwotyZeznania,
    RodzajKwotyZeznania,
    ZapiszKwoteZeznania,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Gdy

# Wspólnika wybiera się tylko w spółce cywilnej, bo tylko tam podatek płaci wspólnik.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))
# Kwotę wpisuje użytkownik na ekranie, więc źródło jest stałe i nie trzeba go pokazywać.
_ZRODLO_UZYTKOWNIKA = "uzytkownik"
_COFNIECIE_WPISU = "Wpis można cofnąć."
_PODPOWIEDZ_RODZAJU = (
    "Dochód działalności z tego kraju już jest wpisany w księdze. "
    "Dochodu z pracy za granicą program nie rozlicza. "
    "Składki zdrowotne z PIT-11 i z ZUS są potrzebne do zwrotu niewykorzystanej ulgi na dzieci."
)
_NAZWY_RODZAJU = (
    (RodzajKwotyZeznania.ZAGRANICA_DOCHOD, "Dochód z zagranicy"),
    (RodzajKwotyZeznania.ZAGRANICA_PODATEK, "Podatek zapłacony za granicą"),
    (RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY, "Dochód zwolniony z zagranicy"),
    (RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "Darowizna, do 6 % dochodu"),
    (RodzajKwotyZeznania.ZWROT_OD_DOCHODU, "Zwrot kwot odliczonych od dochodu"),
    (RodzajKwotyZeznania.ZWROT_OD_PODATKU, "Zwrot kwot odliczonych od podatku"),
    (RodzajKwotyZeznania.ZDROWOTNA_PODATNIKA, "Składka zdrowotna podatnika"),
    (RodzajKwotyZeznania.ZDROWOTNA_MALZONKA, "Składka zdrowotna małżonka"),
)


def _zrodlo_uzytkownika(_: Kontekst) -> str:
    return _ZRODLO_UZYTKOWNIKA


def _dzien_zapisu(p: ZapiszKwoteZeznania) -> date:
    # Przepisy roku czyta się na jego ostatni dzień, tak jak przy pozostałych kwotach zeznania.
    return date(p.rok, 12, 31)


def _dzien_listy(p: PokazKwotyZeznania) -> date:
    return date(p.rok, 12, 31)


def _bez_blokady(_: KwotaZeznania) -> str:
    return ""


def _zapisz(k: Kontekst, p: ZapiszKwoteZeznania) -> KwotaZeznania:
    return usluga_kwoty_zeznania.zapisz_kwote_zeznania(k, p)


def _cofnij(k: Kontekst, p: CofnijKwoteZeznania) -> None:
    usluga_kwoty_zeznania.cofnij_kwote_zeznania(k, p)


def _lista(k: Kontekst, p: PokazKwotyZeznania) -> ListaKwotZeznania:
    return usluga_kwoty_zeznania.lista_kwot_zeznania(k, p)


def _zdanie_zapisu(w: KwotaZeznania) -> str:
    return f"Zapisano kwotę {kwota_tekst(w.kwota)}."


def _zdanie_cofniecia(_: None) -> str:
    return "Cofnięto wpis na liście kwot zeznania."


type OperacjaKwotZeznania = (
    Operacja[ZapiszKwoteZeznania, KwotaZeznania, Never, Never]
    | Operacja[CofnijKwoteZeznania, None, Never, Never]
    | Operacja[PokazKwotyZeznania, ListaKwotZeznania, KwotaZeznania, Never]
)

OPERACJE_KWOTY_ZEZNANIA: tuple[OperacjaKwotZeznania, ...] = (
    Operacja(
        klucz="pit.zeznanie_kwota_zapisz",
        nazwa="Zapisz kwotę zeznania",
        opis="Dochód i podatek z zagranicy, darowiznę, zwrot odliczonych kwot albo składkę zdrowotną za rok.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKwoteZeznania,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj kwoty", nazwy=_NAZWY_RODZAJU, podpowiedz=_PODPOWIEDZ_RODZAJU),
            PoleWejscia(
                nazwa="kraj",
                etykieta="Kraj",
                podpowiedz="Wpisz tylko przy dochodzie i podatku z zagranicy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Kwota w złotych z groszami",
                podpowiedz="Dla zwrotu: bez ulg wpisanych na ekranie Ulgi.",
            ),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło kwoty", ukryte=True, podstaw=_zrodlo_uzytkownika),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        dzien=_dzien_zapisu,
    ),
    Operacja(
        klucz="pit.zeznanie_kwota_cofnij",
        nazwa="Cofnij kwotę zeznania",
        opis="Cofa czynny wpis kwoty zeznania. Wpis zostaje w bazie, a poprawkę robi się nowym wpisem.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKwoteZeznania,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="kwota_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    ),
    Operacja(
        klucz="pit.zeznanie_kwoty",
        nazwa="Kwoty zeznania za rok",
        opis="Wpisane za rok kwoty zeznania: zagranica, darowizna, zwroty i składki zdrowotne.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKwotyZeznania,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="kraj", naglowek="Kraj"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", drugorzedna=True),
            ),
            pusto="Nie ma wpisanych kwot za ten rok.",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="pit.zeznanie_kwota_cofnij",
                    z_wiersza=(("kwota_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        dzien=_dzien_listy,
    ),
)
