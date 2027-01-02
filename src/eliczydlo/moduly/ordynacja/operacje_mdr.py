"""Operacje rejestru schematów podatkowych: lista i zapisy informacji. Bez reguł, SQL i sieci."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_mdr as usluga
from eliczydlo.moduly.ordynacja.dane_mdr import (
    DodajMdr,
    ListaMdr,
    PodatekSchematu,
    PodstawaKorzystajacego,
    PoprawMdrFormularz,
    PokazMdr,
    PotwierdzenieMdr,
    PrzekazanoMdr,
    RodzajMdr,
    RolaWMdr,
    StanMdr,
    WycofajMdr,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_RODZAJU: tuple[tuple[Enum, str], ...] = (
    (RodzajMdr.SCHEMAT, "schemat"),
    (RodzajMdr.STOSOWANIE, "stosowanie"),
)
_NAZWY_ROLI: tuple[tuple[Enum, str], ...] = (
    (RolaWMdr.PROMOTOR, "promotor"),
    (RolaWMdr.KORZYSTAJACY, "korzystający"),
)
_NAZWY_PODSTAWY: tuple[tuple[Enum, str], ...] = (
    (PodstawaKorzystajacego.PROMOTOR_NIE_WYSTEPUJE, "promotor nie występuje"),
    (PodstawaKorzystajacego.NIE_POINFORMOWANY, "nie poinformowany"),
    (PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU, "poinformowany o obowiązku"),
)
_NAZWY_PODATKU: tuple[tuple[Enum, str], ...] = (
    (PodatekSchematu.DOCHODOWY, "dochodowy"),
    (PodatekSchematu.INNY, "inny"),
    (PodatekSchematu.VAT, "VAT"),
    (PodatekSchematu.AKCYZA, "akcyza"),
)

# Najwyżej sześć kolumn w tabeli, a potwierdzenie i NSP są w szczegółach wpisu.
_KOLUMNY: tuple[KolumnaWyniku[StanMdr], ...] = (
    KolumnaWyniku(nazwa="id", naglowek="Nr"),
    KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
    KolumnaWyniku(nazwa="przekaz_do", naglowek="Termin przekazania"),
    KolumnaWyniku(nazwa="przekazano", naglowek="Przekazano"),
    KolumnaWyniku(nazwa="powod_wycofania", naglowek="Powód wycofania"),
    KolumnaWyniku(nazwa="uwaga", naglowek="Uwaga"),
)


def _lista(k: Kontekst, p: PokazMdr) -> ListaMdr:
    return usluga.lista(k)


def _dodaj(k: Kontekst, p: DodajMdr) -> StanMdr:
    return usluga.mdr_dodaj(k, p)


def _przekazano(k: Kontekst, p: PrzekazanoMdr) -> StanMdr:
    return usluga.mdr_przekazano(k, p)


def _potwierdzenie(k: Kontekst, p: PotwierdzenieMdr) -> StanMdr:
    return usluga.mdr_potwierdzenie(k, p)


def _popraw(k: Kontekst, p: PoprawMdrFormularz) -> StanMdr:
    return usluga.mdr_popraw(k, p.poprawa())


def _wycofaj(k: Kontekst, p: WycofajMdr) -> StanMdr:
    return usluga.mdr_wycofaj(k, p)


def _zdanie_dodania(s: StanMdr) -> str:
    return f"Zapisano informację nr {s.id}. Przekaż ją do Szefa KAS w terminie {s.przekaz_do or 'do ustalenia'}."


def _zdanie_przekazania(s: StanMdr) -> str:
    return f"Zapisano dzień przekazania informacji nr {s.id}."


def _zdanie_potwierdzenia(s: StanMdr) -> str:
    return f"Zapisano potwierdzenie informacji nr {s.id}."


def _zdanie_poprawy(s: StanMdr) -> str:
    return f"Zapisano poprawioną informację nr {s.id}. Lista pokazuje tylko ją."


def _zdanie_wycofania(s: StanMdr) -> str:
    return f"Wycofano wpis nr {s.id}."


_POLA_DODANIA: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj informacji", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(nazwa="podatek", etykieta="Podatek", nazwy=_NAZWY_PODATKU),
    PoleWejscia(nazwa="rola", etykieta="Rola w schemacie", nazwy=_NAZWY_ROLI, nieobowiazkowe=True),
    PoleWejscia(nazwa="podstawa", etykieta="Podstawa korzystającego", nazwy=_NAZWY_PODSTAWY, nieobowiazkowe=True),
    PoleWejscia(nazwa="data_zdarzenia", etykieta="Pierwszy dzień zdarzenia", nieobowiazkowe=True),
    PoleWejscia(nazwa="poinformowano", etykieta="Dzień poinformowania o obowiązku", nieobowiazkowe=True),
    PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", nieobowiazkowe=True),
    PoleWejscia(nazwa="koniec_okresu", etykieta="Koniec roku podatkowego", nieobowiazkowe=True),
    PoleWejscia(nazwa="nsp", etykieta="Numer schematu NSP", nieobowiazkowe=True),
    PoleWejscia(nazwa="korzysc", etykieta="Korzyść w zł", nieobowiazkowe=True),
    PoleWejscia(nazwa="korzysc_szacunkowa", etykieta="Korzyść szacunkowa?"),
    PoleWejscia(nazwa="transgraniczny", etykieta="Schemat transgraniczny?"),
    PoleWejscia(nazwa="zgloszony_przed_zmiana", etykieta="Zgłoszony przed zmianą przepisów?"),
)


type OperacjaMdr = (
    Operacja[PokazMdr, ListaMdr, StanMdr, Never]
    | Operacja[DodajMdr, StanMdr, Never, Never]
    | Operacja[PrzekazanoMdr, StanMdr, Never, Never]
    | Operacja[PotwierdzenieMdr, StanMdr, Never, Never]
    | Operacja[PoprawMdrFormularz, StanMdr, Never, Never]
    | Operacja[WycofajMdr, StanMdr, Never, Never]
)

OPERACJE_MDR: tuple[OperacjaMdr, ...] = (
    Operacja(
        klucz="ordynacja.mdr",
        nazwa="Schematy podatkowe",
        opis="Pokazuje informacje o schematach podatkowych, także wycofane z powodem.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazMdr,
        wykonaj=_lista,
        pola=(),
        wynik=WynikLista(
            kolumny=_KOLUMNY,
            pusto="Nie ma informacji o schematach podatkowych.",
            dodaj="ordynacja.mdr_dodaj",
        ),
    ),
    Operacja(
        klucz="ordynacja.mdr_dodaj",
        nazwa="Dodaj informację o schemacie",
        opis="Zapisuje informację o schemacie albo o stosowaniu schematu i liczy jej termin.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajMdr,
        wykonaj=_dodaj,
        pola=_POLA_DODANIA,
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Pomyłkowy wpis wycofaj z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.mdr_przekazano",
        nazwa="Zapisz dzień przekazania",
        opis="Zapisuje dzień, w którym przekazano informację o schemacie.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzekazanoMdr,
        wykonaj=_przekazano,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Informacja"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień przekazania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_przekazania),
    ),
    Operacja(
        klucz="ordynacja.mdr_potwierdzenie",
        nazwa="Zapisz potwierdzenie",
        opis="Zapisuje dzień potwierdzenia i numer schematu z potwierdzenia.",
        skutek=Skutek.ZAPIS,
        polecenie=PotwierdzenieMdr,
        wykonaj=_potwierdzenie,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Informacja"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień potwierdzenia"),
            PoleWejscia(nazwa="nsp", etykieta="Numer schematu NSP"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_potwierdzenia),
    ),
    Operacja(
        klucz="ordynacja.mdr_popraw",
        nazwa="Popraw przekazaną informację",
        opis="Dopisuje nowy wpis, który zastępuje przekazaną informację.",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawMdrFormularz,
        wykonaj=_popraw,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Informacja do poprawy"),
            PoleWejscia(nazwa="przekazano", etykieta="Dzień przekazania poprawionej", nieobowiazkowe=True),
            *_POLA_DODANIA,
        ),
        wynik=WynikKarta(zdanie=_zdanie_poprawy),
    ),
    Operacja(
        klucz="ordynacja.mdr_wycofaj",
        nazwa="Wycofaj wpis",
        opis="Wycofuje wpis nieprzekazanej informacji z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajMdr,
        wykonaj=_wycofaj,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Informacja"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
    ),
)
