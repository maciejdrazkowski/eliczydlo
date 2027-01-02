"""Operacje podstawy Funduszu Pracy i FS: zapis podstawy, gdy składki społeczne za miesiąc są wpisane ręcznie.

Cofnięcie idzie przez `rdzen.wpis_cofnij`, bo wpis podstawy jest kwotą wpisaną w rdzeniu, tak jak w kartotece ZUS.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_fundusze
from eliczydlo.moduly.zus.dane_fundusze import WynikPodstawyFp, ZapiszPodstaweFp
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu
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


def _zdanie_zapisu(w: WynikPodstawyFp) -> str:
    return f"Zapisano podstawę FP i FS (wpis {w.id})."


def _pytanie_zapisu(p: SkutekZapisu) -> str:
    return f"Zapisać podstawę FP i FS? Będzie: {p.po}"


type OperacjaFundusze = Operacja[ZapiszPodstaweFp, WynikPodstawyFp, Never, SkutekZapisu]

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
        cofa_operacja=CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "tabela"),)),
    ),
)
