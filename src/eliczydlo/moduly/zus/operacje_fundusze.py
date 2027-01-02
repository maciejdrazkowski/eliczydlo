"""Operacje podstawy Funduszu Pracy i FS: zapis i cofnięcie podstawy, gdy składki społeczne za miesiąc są wpisane ręcznie.

Cofnięcie idzie przez `usluga_zapisy.cofnij_kwote`, tak jak kwota ręczna składek w kartotece ZUS (N07-1-7).
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_fundusze
from eliczydlo.moduly.zus.dane_fundusze import CofnijPodstawe, ZapiszPodstaweFp
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu, WynikZapisu
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
)
from eliczydlo.silnik.kontekst import Kontekst

# Podstawę wpisuje się dla właściciela, wspólnika i osoby współpracującej, tak jak składki.
_ROLE_PODSTAWY = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_PODSTAWY
    )


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano podstawę FP i FS (wpis {w.id})."


def _pytanie_zapisu(p: SkutekZapisu) -> str:
    return f"Zapisać podstawę FP i FS? Będzie: {p.po}"


def _zdanie_cofniecia(w: WynikZapisu) -> str:
    return f"Cofnięto podstawę FP i FS (wpis {w.id})."


def _pytanie_cofniecia(p: SkutekZapisu) -> str:
    return f"Cofnąć podstawę FP i FS? Była: {p.przed}"


type OperacjaFundusze = (
    Operacja[ZapiszPodstaweFp, WynikZapisu, Never, SkutekZapisu]
    | Operacja[CofnijPodstawe, WynikZapisu, Never, SkutekZapisu]
)

OPERACJE: tuple[OperacjaFundusze, ...] = (
    Operacja(
        klucz="zus.podstawa_fp_zapisz",
        nazwa="Podstawa FP i FS",
        opis=(
            "Zapisuje podstawę Funduszu Pracy i FS za miesiąc. Potrzebna, gdy składki społeczne za ten miesiąc "
            "są wpisane jako jedna kwota."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPodstaweFp,
        wykonaj=usluga_fundusze.zapisz_podstawa_fp,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc", podpowiedz="Miesiąc, za który wpisujesz podstawę."),
            PoleWejscia(
                nazwa="podstawa", etykieta="Podstawa FP i FS", podpowiedz="Kwota w złotych, nie mniej niż zero.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_fundusze.podglad_podstawa_fp_zapisz,
            pytanie=_pytanie_zapisu,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Zapisz podstawę",
        ),
        cofa_operacja=CofaOperacja("zus.podstawa_fp_cofnij", "wpis_id", "id"),
    ),
    Operacja(
        klucz="zus.podstawa_fp_cofnij",
        nazwa="Cofnij podstawę FP i FS",
        opis="Cofa wpisaną podstawę Funduszu Pracy i FS za miesiąc. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPodstawe,
        wykonaj=usluga_fundusze.cofnij_podstawe_fp,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc", podpowiedz="Miesiąc, z którego cofasz podstawę."),
            PoleWejscia(nazwa="wpis_id", etykieta="Numer wpisu", podpowiedz="Numer wpisu z zapisu podstawy."),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Podstawę można wpisać ponownie zapisem podstawy.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_fundusze.podglad_cofnij_podstawe_fp,
            pytanie=_pytanie_cofniecia,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Cofnij podstawę",
        ),
    ),
)
