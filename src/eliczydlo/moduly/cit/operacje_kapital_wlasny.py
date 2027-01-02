"""Operacje kosztu dopłat i zatrzymanego zysku CIT: wkłady, cofnięcie wkładu, koszt roku i zwrot.

Żadnych reguł i SQL: to robi usługa. Nazwy członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_kapital_wlasny as usluga
from eliczydlo.moduly.cit.dane_kapital_wlasny import (
    CofnietyWklad,
    CofnijWklad,
    DodajWklad,
    KosztKapitalu,
    RodzajKapitalu,
    UjmijKosztKapitalu,
    WynikZwrotu,
    ZapisanyWklad,
    ZwrocDoplate,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
)
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_RODZAJU = (
    (RodzajKapitalu.DOPLATA, "Dopłata wniesiona do spółki"),
    (RodzajKapitalu.ZYSK_ZATRZYMANY, "Zysk przekazany na kapitał rezerwowy lub zapasowy"),
)

_COFNIECIE_WKLADU = "Cofnij wkład, żeby przestał liczyć się do kosztu."


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien:%d.%m.%Y}"


def _zdanie_wkladu(w: ZapisanyWklad) -> str:
    nazwa = "dopłatę" if w.rodzaj is RodzajKapitalu.DOPLATA else "zysk zatrzymany"
    return f"Zapisano wkład: {nazwa} na {kwota_tekst(w.kwota)} zł."


def _zdanie_cofniecia(w: CofnietyWklad) -> str:
    return f"Cofnięto wkład numer {w.wklad_id}."


def _zdanie_kosztu(w: KosztKapitalu) -> str:
    zdanie = f"Ujęto koszt kapitału za rok do {_data(w.rok_koniec)}: {kwota_tekst(w.kwota)} zł."
    if w.zastapiono:
        zdanie += " Poprzednie ujęcie tego roku odwrócono."
    return zdanie


def _zdanie_zwrotu(w: WynikZwrotu) -> str:
    if w.przychod == 0:
        return "Zwrot zapisany. Po upływie 3 lat nie ma przychodu."
    zdanie = f"Zapisano przychód ze zwrotu: {kwota_tekst(w.przychod)} zł."
    if w.niejasne:
        zdanie += " Przepis mówi o zwrocie dopłaty, więc wypłatę zysku sprawdź z doradcą."
    return zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKapital = (
    Operacja[DodajWklad, ZapisanyWklad, Never, Never]
    | Operacja[CofnijWklad, CofnietyWklad, Never, Never]
    | Operacja[UjmijKosztKapitalu, KosztKapitalu, Never, Never]
    | Operacja[ZwrocDoplate, WynikZwrotu, Never, Never]
)

_COFA_WKLAD = CofaOperacja(operacja="cit.wklad_kapitalu_cofnij", pole_polecenia="wklad_id", pole_wyniku="id")

OPERACJE_KAPITAL_WLASNY: tuple[OperacjaKapital, ...] = (
    Operacja(
        klucz="cit.wklad_kapitalu_dodaj",
        nazwa="Dodaj wkład kapitałowy",
        opis="Dopłata albo zysk zatrzymany, który może dać koszt w trzech latach podatkowych",
        skutek=Skutek.ZAPIS,
        polecenie=DodajWklad,
        wykonaj=usluga.dodaj_wklad,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj wkładu", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych z groszami"),
            PoleWejscia(nazwa="data_wplywu", etykieta="Dzień wpływu na rachunek spółki"),
            PoleWejscia(nazwa="na_pokrycie_straty", etykieta="Przeznaczony na pokrycie straty bilansowej"),
            PoleWejscia(nazwa="bez_uzasadnienia", etykieta="Brak uzasadnienia ekonomicznego"),
            PoleWejscia(nazwa="dekret_id", etykieta="Numer dekretu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wkladu),
        cofniecie=_COFNIECIE_WKLADU,
        cofa_operacja=_COFA_WKLAD,
    ),
    Operacja(
        klucz="cit.wklad_kapitalu_cofnij",
        nazwa="Cofnij wkład kapitałowy",
        opis="Cofnięcie zostawia wpis w dzienniku i zdejmuje wkład z liczenia kosztu",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWklad,
        wykonaj=usluga.cofnij_wklad,
        pola=(
            PoleWejscia(nazwa="wklad_id", etykieta="Numer wkładu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="",
    ),
    Operacja(
        klucz="cit.koszt_kapitalu_ujmij",
        nazwa="Ujmij koszt kapitału za rok",
        opis="Koszt z wkładów objętych kosztem, najwyżej do limitu. Ponowne ujęcie roku odwraca poprzednie",
        skutek=Skutek.ZAPIS,
        polecenie=UjmijKosztKapitalu,
        wykonaj=usluga.ujmij_koszt_kapitalu,
        pola=(
            PoleWejscia(nazwa="rok_koniec", etykieta="Ostatni dzień roku podatkowego"),
            PoleWejscia(
                nazwa="stopa_referencyjna",
                etykieta="Stopa referencyjna NBP ułamkiem, np. 0,04 dla 4 %",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kosztu),
        cofniecie="",
    ),
    Operacja(
        klucz="cit.doplata_zwrot",
        nazwa="Zwrot dopłaty albo zysku zatrzymanego",
        opis="Zwrot wkładu: przychód z odliczonego kosztu, gdy wypada przed upływem 3 lat",
        skutek=Skutek.ZAPIS,
        polecenie=ZwrocDoplate,
        wykonaj=usluga.zwroc_doplate,
        pola=(
            PoleWejscia(nazwa="wklad_id", etykieta="Numer wkładu"),
            PoleWejscia(nazwa="dzien_zwrotu", etykieta="Dzień zwrotu"),
            PoleWejscia(nazwa="zwrocono", etykieta="Zwrócona kwota w złotych z groszami"),
            PoleWejscia(
                nazwa="przejecie",
                etykieta="Spółka jest przejmowana albo przekształcana przed upływem 3 lat",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zwrotu),
        cofniecie="",
    ),
)
