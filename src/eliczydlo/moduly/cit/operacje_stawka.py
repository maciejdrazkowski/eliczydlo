"""Operacje odpowiedzi o stawce CIT: zapis stanu małego podatnika, utworzenia spółki i wkładów za rok podatkowy."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_stawka
from eliczydlo.moduly.cit.dane_stawka import OpiszStawke, Utworzenie, WkladDoInnego, WynikStawki
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_UTWORZENIA = (
    (Utworzenie.ZWYKLE, "Zwykłe, bez przekształcenia i wkładu"),
    (Utworzenie.PRZEKSZTALCENIE_POLACZENIE_PODZIAL, "Przekształcenie, połączenie albo podział"),
    (Utworzenie.WKLAD_ZALOZYCIELI, "Wkład założycieli"),
    (Utworzenie.MAJATEK_Z_LIKWIDACJI, "Majątek z likwidacji innych podatników"),
    (Utworzenie.WKLAD_PO_UTWORZENIU, "Wkład po utworzeniu"),
)
_NAZWY_WKLADU_DO_INNEGO = (
    (WkladDoInnego.BRAK, "Brak"),
    (WkladDoInnego.PODZIAL, "Podział spółki"),
    (WkladDoInnego.WKLAD, "Wkład do innego podmiotu"),
    (WkladDoInnego.MAJATEK_Z_LIKWIDACJI, "Majątek z likwidacji"),
)


def _zdanie(w: WynikStawki) -> str:
    return w.zdanie


def _dzien(p: OpiszStawke) -> date:
    return p.rok


type OperacjaStawka = Operacja[OpiszStawke, WynikStawki, Never, Never]

OPERACJE_STAWKA: tuple[OperacjaStawka, ...] = (
    Operacja(
        klucz="cit.stawka_odpowiedz",
        nazwa="Odpowiedzi o stawce CIT",
        opis="Przychód z VAT poprzedniego roku, przychody z art. 21 i 22, utworzenie spółki i wkłady",
        skutek=Skutek.ZAPIS,
        polecenie=OpiszStawke,
        wykonaj=usluga_stawka.opisz_stawke,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Dzień w roku podatkowym"),
            PoleWejscia(nazwa="przychod_z_vat_poprzedni_rok", etykieta="Przychód z VAT w poprzednim roku podatkowym"),
            PoleWejscia(nazwa="przychody_art_21_22", etykieta="Przychody z art. 21 i 22 w roku"),
            PoleWejscia(nazwa="utworzenie", etykieta="Jak powstała spółka", nazwy=_NAZWY_UTWORZENIA),
            PoleWejscia(nazwa="wklad_otrzymany", etykieta="Wartość wkładu otrzymanego"),
            PoleWejscia(
                nazwa="wklad_do_innego", etykieta="Wkład albo podział do innego podmiotu", nazwy=_NAZWY_WKLADU_DO_INNEGO
            ),
            PoleWejscia(nazwa="wklad_wniesiony", etykieta="Wartość wkładu wniesionego do innego podmiotu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz odpowiedzi jeszcze raz z poprawną wartością.",
        dzien=_dzien,
    ),
)
