"""Operacja listy spraw rocznych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja import usluga_sprawy_roczne
from eliczydlo.moduly.ordynacja.dane_sprawy_roczne import (
    PokazSprawyRoczne,
    StanRoczny,
    WierszRoczny,
    WynikSprawRocznych,
)
from eliczydlo.operacje.deklaracja import (
    FiltrListy,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_STANU = (
    (StanRoczny.ZABLOKOWANE, "Najpierw uzupełnij braki"),
    (StanRoczny.GOTOWE, "Można zrobić"),
    (StanRoczny.PLIK_ZAPISANY, "Plik jest, brak złożenia"),
    (StanRoczny.ZROBIONE, "Zrobione"),
)


def _lista(k: Kontekst, p: PokazSprawyRoczne) -> WynikSprawRocznych:
    return usluga_sprawy_roczne.sprawy_roczne(k, p)


def _adres(wiersz: WierszRoczny) -> str:
    return wiersz.adres


def _do_zrobienia(wiersz: WierszRoczny) -> bool:
    return wiersz.stan is not StanRoczny.ZROBIONE


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R zostaje Never.
type OperacjaSprawRocznych = Operacja[PokazSprawyRoczne, WynikSprawRocznych, WierszRoczny, Never]

OPERACJE: tuple[OperacjaSprawRocznych, ...] = (
    Operacja(
        klucz="ordynacja.sprawy_roczne",
        nazwa="Sprawy roczne",
        opis="Sprawy za rok: zamknięcia, zeznania, JPK i sprawozdania, z ich stanem, terminem i brakami.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSprawyRoczne,
        wykonaj=_lista,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="nazwa", naglowek="Co zrobić", adres=_adres),
                KolumnaWyniku(nazwa="stan", naglowek="Stan", nazwy=_NAZWY_STANU),
                KolumnaWyniku(nazwa="termin", naglowek="Termin", brak="bez terminu"),
                KolumnaWyniku(nazwa="braki", naglowek="Czego brakuje", brak=""),
                KolumnaWyniku(nazwa="dopisek", naglowek="Uwaga", brak=""),
            ),
            pusto="W tym roku nie ma spraw rocznych.",
            filtry=(FiltrListy(klucz="do_zrobienia", etykieta="Do zrobienia", warunek=_do_zrobienia),),
        ),
        menu=Menu("Podatki", 45),
    ),
)
