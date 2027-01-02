"""Operacje tytułu podlegania: zapis rodzaju renty, od którego zależy zbieg tytułów właściciela."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_tytul
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_tytul import RodzajRenty, ZapiszRodzajRenty
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# Osoby, których renta może dotyczyć: właściciel, wspólnik i osoba współpracująca.
_ROLE_DO_WYBORU = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)

_NAZWY_RENTY = (
    (RodzajRenty.NIEZDOLNOSC.value, "Renta z tytułu niezdolności do pracy"),
    (RodzajRenty.INNA.value, "Inna renta"),
)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Formularz nie ma domyślnej osoby, więc każdy zapis wskazuje ją sam.
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_DO_WYBORU
    )


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano rodzaj renty (wpis {w.id})."


def _pytanie_zapisu(p: SkutekZapisu) -> str:
    return f"Zapisać rodzaj renty? Było: {p.przed} Będzie: {p.po}"


type OperacjaRenty = Operacja[ZapiszRodzajRenty, WynikZapisu, Never, SkutekZapisu]

OPERACJE: tuple[OperacjaRenty, ...] = (
    Operacja(
        klucz="zus.rodzaj_renty_zapisz",
        nazwa="Rodzaj renty",
        opis=(
            "Renta z tytułu niezdolności do pracy albo inna renta. Od niej zależy, czy emerytalne i rentowe "
            "z działalności są obowiązkowe."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRodzajRenty,
        wykonaj=usluga_tytul.zapisz_rodzaj_renty,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień renty."),
            PoleWejscia(nazwa="do", etykieta="Do", podpowiedz="Ostatni dzień renty."),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj renty", nazwy=_NAZWY_RENTY),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_tytul.podglad_zapisz_rodzaj_renty,
            pytanie=_pytanie_zapisu,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Zapisz rodzaj renty",
        ),
    ),
)
