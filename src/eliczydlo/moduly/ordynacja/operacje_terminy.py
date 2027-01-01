"""Operacje listy terminów: lista, oznaczenie wykonania i cofnięcie oznaczenia. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja import usluga_terminy
from eliczydlo.moduly.ordynacja.dane_terminy import (
    CofnijTermin,
    PokazTerminy,
    StanTerminu,
    TerminNaLiscie,
    WynikOznaczenia,
    WynikTerminow,
    ZalatwTermin,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    FiltrListy,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_STANU = (
    (StanTerminu.PO_TERMINIE, "Po terminie"),
    (StanTerminu.PILNE, "Pilne"),
    (StanTerminu.CZEKA, "Czeka"),
    (StanTerminu.ZROBIONE, "Zrobione"),
)


def _lista(k: Kontekst, p: PokazTerminy) -> WynikTerminow:
    return usluga_terminy.terminy(k, p)


def _zalatw(k: Kontekst, p: ZalatwTermin) -> WynikOznaczenia:
    usluga_terminy.zalatw_termin(k, p)
    return WynikOznaczenia(
        wskazanie=p.wskazanie,
        zdanie="Termin oznaczony jako wykonany. Wpłata ani złożenie dokumentu nie zostały zapisane.",
    )


def _cofnij(k: Kontekst, p: CofnijTermin) -> WynikOznaczenia:
    usluga_terminy.cofnij_termin(k, p)
    return WynikOznaczenia(
        wskazanie=p.wskazanie,
        zdanie="Oznaczenie cofnięte. Termin wraca na listę jako niewykonany.",
    )


def _zdanie(wynik: WynikOznaczenia) -> str:
    return wynik.zdanie


def _po_terminie(wiersz: TerminNaLiscie) -> bool:
    return wiersz.stan is StanTerminu.PO_TERMINIE


def _pilne(wiersz: TerminNaLiscie) -> bool:
    return wiersz.stan is StanTerminu.PILNE


def _blokada_zalatw(wiersz: TerminNaLiscie) -> str:
    if wiersz.stan is StanTerminu.ZROBIONE:
        return "Ten termin jest już oznaczony."
    if wiersz.powtorzone:
        return "Program nie odróżnia dwóch takich terminów."
    return ""


def _blokada_cofnij(wiersz: TerminNaLiscie) -> str:
    if wiersz.zobowiazanie.zalatwiono is not None:
        return "Ten termin zamknęła zapisana wpłata albo złożenie."
    if wiersz.oswiadczenie_id is None:
        return "Ten termin nie jest oznaczony."
    return ""


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaTerminow = (
    Operacja[PokazTerminy, WynikTerminow, TerminNaLiscie, Never]
    | Operacja[ZalatwTermin, WynikOznaczenia, Never, Never]
    | Operacja[CofnijTermin, WynikOznaczenia, Never, Never]
)

OPERACJE: tuple[OperacjaTerminow, ...] = (
    Operacja(
        klucz="ordynacja.terminy",
        nazwa="Terminy",
        opis="Obowiązki z terminami za okres, z ich stanem i kwotą do zapłaty. Zaległości z wcześniejszych okresów można dołączyć.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazTerminy,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="okres", etykieta="Okres"),
            PoleWejscia(nazwa="zalegle", etykieta="Dołącz zaległości sprzed okresu"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="dzien", naglowek="Termin"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Co zrobić"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota", brak=""),
                KolumnaWyniku(nazwa="opis_kwoty", naglowek="Zapłata"),
                KolumnaWyniku(nazwa="stan", naglowek="Stan", nazwy=_NAZWY_STANU),
                KolumnaWyniku(nazwa="wykonano", naglowek="Wykonano", brak=""),
            ),
            pusto="W tym okresie nie ma terminów.",
            panel=(
                KolumnaWyniku(nazwa="komunikat_kwoty", naglowek="Dlaczego nie ma kwoty", brak=""),
                KolumnaWyniku(nazwa="co_dalej_kwoty", naglowek="Co dalej", brak=""),
            ),
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ordynacja.termin_zalatw",
                    z_wiersza=(("wskazanie", "wskazanie"),),
                    blokada=_blokada_zalatw,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.termin_cofnij",
                    z_wiersza=(("wskazanie", "wskazanie"),),
                    blokada=_blokada_cofnij,
                ),
            ),
            filtry=(
                FiltrListy(klucz="po_terminie", etykieta="Po terminie", warunek=_po_terminie),
                FiltrListy(klucz="pilne", etykieta="Pilne", warunek=_pilne),
            ),
        ),
        ekran="/terminy",
    ),
    Operacja(
        klucz="ordynacja.termin_zalatw",
        nazwa="Oznacz termin jako wykonany",
        opis="Oznacza sprawę załatwioną poza programem. Nie zapisuje wpłaty ani złożenia dokumentu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZalatwTermin,
        wykonaj=_zalatw,
        pola=(
            PoleWejscia(nazwa="wskazanie", etykieta="Termin"),
            PoleWejscia(nazwa="wykonano", etykieta="Dzień wykonania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij oznaczenie na liście terminów.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.termin_cofnij",
            pole_polecenia="wskazanie",
            pole_wyniku="wskazanie",
        ),
    ),
    Operacja(
        klucz="ordynacja.termin_cofnij",
        nazwa="Cofnij oznaczenie terminu",
        opis="Cofa oznaczenie wykonania. Zapis zostaje w dzienniku, a termin wraca na listę jako niewykonany.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijTermin,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="wskazanie", etykieta="Termin"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Oznacz termin jeszcze raz.",
    ),
)
