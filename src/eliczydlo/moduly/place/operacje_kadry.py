"""Operacje zwolnień z art. 21 PIT i obowiązków kadrowych. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.place import usluga_kadry as usluga
from eliczydlo.moduly.place.dane_kadry import (
    DodajZwolnienie,
    ListaObowiazkow,
    ObowiazkiKadrowe,
    PunktArt21,
    WierszObowiazku,
    WycofajZwolnienie,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_PUNKTU = (
    (PunktArt21.MLODZI_148, "Osoba do 26 lat, rezygnacja z punktu 148"),
    (PunktArt21.POWROT_152, "Powrót do Polski, punkt 152"),
    (PunktArt21.RODZINA_153, "Rodzina, punkt 153"),
    (PunktArt21.SENIOR_154, "Senior, punkt 154"),
)


def _zdanie_dodania(numer: int) -> str:
    return f"Zapisano zwolnienie nr {numer}."


def _zdanie_wycofania(_: None) -> str:
    return "Zwolnienie wycofano od dnia wpisu. Wiersz zostaje w kartotece."


def _dzien_od(p: DodajZwolnienie) -> date:
    return p.od


def _dzien_obowiazkow(p: ObowiazkiKadrowe) -> date:
    return p.dzien


type OperacjaKadry = (
    Operacja[DodajZwolnienie, int, Never, Never]
    | Operacja[WycofajZwolnienie, None, Never, Never]
    | Operacja[ObowiazkiKadrowe, ListaObowiazkow, WierszObowiazku, Never]
)

OPERACJE_KADRY: tuple[OperacjaKadry, ...] = (
    Operacja(
        klucz="place.zwolnienie_dodaj",
        nazwa="Dodaj zwolnienie z art. 21",
        opis="Zapisuje rezygnację z punktu 148 albo oświadczenie o punktach 152 do 154 dla umowy.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajZwolnienie,
        wykonaj=usluga.dodaj_zwolnienie,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="punkt", etykieta="Punkt art. 21 ust. 1", nazwy=_NAZWY_PUNKTU),
            PoleWejscia(nazwa="stosuj", etykieta="Czy stosować punkt (przy rezygnacji z punktu 148 nie)"),
            PoleWejscia(
                nazwa="rok_od",
                etykieta="Rok początku, tylko przy powrocie do Polski",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rok_do",
                etykieta="Rok końca, tylko przy powrocie do Polski",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień zwolnienia"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień zwolnienia, puste znaczy do odwołania", nieobowiazkowe=True),
            PoleWejscia(nazwa="data_oswiadczenia", etykieta="Data oświadczenia albo rezygnacji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Wycofaj zwolnienie na liście.",
        dzien=_dzien_od,
    ),
    Operacja(
        klucz="place.zwolnienie_wycofaj",
        nazwa="Wycofaj zwolnienie z art. 21",
        opis="Kończy czynne zwolnienie od dnia wycofania. Wiersz zostaje w kartotece.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZwolnienie,
        wykonaj=usluga.wycofaj_zwolnienie,
        pola=(PoleWejscia(nazwa="zwolnienie_id", etykieta="Numer zwolnienia"),),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Dodaj zwolnienie jeszcze raz.",
    ),
    Operacja(
        klucz="place.obowiazki_kadrowe",
        nazwa="Obowiązki kadrowe na dzień",
        opis="Terminy informacji o warunkach, akt, badań i regulaminów dla wskazanego dnia.",
        skutek=Skutek.ODCZYT,
        polecenie=ObowiazkiKadrowe,
        wykonaj=usluga.obowiazki_kadrowe,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień dopuszczenia albo ustania zatrudnienia"),
            PoleWejscia(nazwa="uklad_zbiorowy", etykieta="Czy firma ma układ zbiorowy pracy"),
            PoleWejscia(
                nazwa="reguly_w_regulaminie_pracy",
                etykieta="Czy reguły przeciwdziałania mobbingowi są w regulaminie pracy",
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="obowiazek", naglowek="Obowiązek"),
                KolumnaWyniku(nazwa="termin", naglowek="Termin", brak=""),
                KolumnaWyniku(nazwa="uwaga", naglowek="Uwaga"),
            ),
            pusto="Na ten dzień nie ma obowiązków kadrowych.",
        ),
        dzien=_dzien_obowiazkow,
    ),
)
