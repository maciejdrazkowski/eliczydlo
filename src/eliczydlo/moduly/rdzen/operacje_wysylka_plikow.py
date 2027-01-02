"""Operacje wysyłki plików do kopii zdalnej oraz zdania wyniku wysyłki kopii.

Zdania są tutaj, bo `operacje_kopie` i `operacje` je obie wołają, a `operacje` importuje oba te pliki.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen.dane import WynikWysylkiKopii
from eliczydlo.moduly.rdzen.dane_wysylka_plikow import PodgladWysylki, WynikWysylkiPlikow, WyslijPliki
from eliczydlo.moduly.rdzen.usluga_wysylka_plikow import (
    odczytaj_wynik_plikow,
    podglad_wyslij_pliki,
    wyslij_pliki_potwierdzone,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    Skutek,
    StanWykonania,
    WynikKarta,
)
from eliczydlo.silnik.odmowa import OpisOdmowy

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R zostaje Never.
type OperacjaPlikow = Operacja[WyslijPliki, WynikWysylkiPlikow, Never, PodgladWysylki]

# Dane potwierdzenia wysyłki. Kopia i skrót są puste przy samych plikach, a katalogi przy wskazanej kopii.
KOLUMNY_POTWIERDZENIA_WYSYLKI: tuple[KolumnaWyniku[PodgladWysylki], ...] = (
    KolumnaWyniku("kopia", "Kopia"),
    KolumnaWyniku("sha256", "Skrót"),
    KolumnaWyniku("cele", "Cele"),
    KolumnaWyniku("katalogi", "Katalogi"),
)


def zdanie_wysylki_kopii(w: WynikWysylkiKopii) -> str:
    # Skasowane kopie lokalne i nieudane kasowania idą do wyniku, bo użytkownik nie zagląda do dziennika.
    czesci = [f"Wysłano kopię {w.nazwa} do: {', '.join(w.cele)}."]
    if w.skasowane:
        czesci.append(f"Skasowano kopie lokalne: {', '.join(w.skasowane)}.")
    czesci.extend(_z_kropka(uwaga) for uwaga in w.uwagi)
    if w.pliki is not None:
        czesci.append(_zdanie_plikow(w.pliki))
    if w.pliki_odmowa is not None:
        czesci.append("Baza jest wysłana. Plików nie wysłano do końca.")
    return " ".join(czesci)


def stan_wysylki_kopii(w: WynikWysylkiKopii) -> StanWykonania | OpisOdmowy:
    # Przerwane pliki zostawiają wysłaną bazę, więc wynik jest odmową i kończy się kodem 1.
    return StanWykonania.WYKONANE if w.pliki_odmowa is None else w.pliki_odmowa


def stan_wysylki_plikow(_w: WynikWysylkiPlikow) -> StanWykonania:
    # Przerwanie plików zgłasza odmowę wyjątkiem, więc udany wynik zawsze oznacza wykonanie.
    return StanWykonania.WYKONANE


def _zdanie_plikow(w: WynikWysylkiPlikow) -> str:
    wyslane = ", ".join(f"{wyslany.cel}/{wyslany.katalog}" for wyslany in w.wyslane)
    czesci = [f"Wysłano pliki: {wyslane}."]
    if w.pominiete:
        czesci.append(f"Pominięto, bo nie ma: {', '.join(w.pominiete)}.")
    return " ".join(czesci)


def _z_kropka(tekst: str) -> str:
    return tekst if tekst.endswith(".") else f"{tekst}."


OPERACJE_WYSYLKI_PLIKOW: tuple[OperacjaPlikow, ...] = (
    Operacja(
        klucz="rdzen.pliki_wyslij",
        nazwa="Wyślij pliki",
        opis="Wysyła katalogi bieżące, eksporty i załączniki do aktywnych celów i sprawdza kopię w każdym z nich.",
        skutek=Skutek.SIEC,
        polecenie=WyslijPliki,
        wykonaj=wyslij_pliki_potwierdzone,
        pola=(),
        wynik=WynikKarta(_zdanie_plikow),
        potwierdzenie=KrokPotwierdzenia(
            podglad=podglad_wyslij_pliki,
            pytanie=lambda _p: "Wysłać pliki do kopii zdalnej?",
            dane=KOLUMNY_POTWIERDZENIA_WYSYLKI,
            przycisk="Wyślij pliki",
        ),
        cofniecie="Wysłane pliki usuniesz tylko w miejscu kopii.",
        stan_wyniku=stan_wysylki_plikow,
        odczytaj_wynik=odczytaj_wynik_plikow,
        menu=Menu("Ustawienia", 42),
    ),
)
