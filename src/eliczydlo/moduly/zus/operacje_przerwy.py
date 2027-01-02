"""Operacje zawieszenia i niezdolności do pracy: zapis i cofnięcie niezdolności, odczyt zawieszenia na opiekę."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_niezdolnosc, usluga_zawieszenie
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_przerwy import CofnijNiezdolnosc, SprawdzOpieke, WynikOpieki, ZapiszNiezdolnosc
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# Niezdolność może dotyczyć właściciela, wspólnika i osoby współpracującej, tak jak renta.
_ROLE_NIEZDOLNOSCI = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)

_PODPOWIEDZ_ZASILKU = (
    "Przy dobrowolnym chorobowym zasiłek przysługuje po 90 dniach ubezpieczenia "
    "i bez zaległości ponad 1 % płacy minimalnej."
)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}")
        for o in usluga_osoby.osoby(k, None)
        if o.rola in _ROLE_NIEZDOLNOSCI
    )


def _wybory_wlasciciela(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola is Rola.WLASCICIEL
    )


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano niezdolność do pracy (wpis {w.id})."


def _pytanie_zapisu(p: SkutekZapisu) -> str:
    return f"Zapisać niezdolność do pracy? Będzie: {p.po}"


def _zdanie_cofniecia(w: WynikZapisu) -> str:
    return f"Cofnięto wpis niezdolności do pracy (wpis {w.id})."


def _pytanie_cofniecia(p: SkutekZapisu) -> str:
    return f"Cofnąć wpis niezdolności? Był: {p.przed}"


def _zdanie_opieki(w: WynikOpieki) -> str:
    return f"Zawieszenie na opiekę może trwać najpóźniej do {w.najpozniejszy_koniec:%d.%m.%Y}."


type OperacjaPrzerwy = (
    Operacja[ZapiszNiezdolnosc, WynikZapisu, Never, SkutekZapisu]
    | Operacja[CofnijNiezdolnosc, WynikZapisu, Never, SkutekZapisu]
    | Operacja[SprawdzOpieke, WynikOpieki, Never, Never]
)

OPERACJE: tuple[OperacjaPrzerwy, ...] = (
    Operacja(
        klucz="zus.niezdolnosc_zapisz",
        nazwa="Niezdolność do pracy",
        opis="Zapisuje okres niezdolności do pracy. Dni z zasiłkiem zmniejszają podstawę składek.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszNiezdolnosc,
        wykonaj=usluga_niezdolnosc.zapisz_niezdolnosc,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień niezdolności."),
            PoleWejscia(nazwa="do", etykieta="Do", podpowiedz="Ostatni dzień niezdolności."),
            PoleWejscia(nazwa="warunki_zasilku", etykieta="Zasiłek przysługuje", podpowiedz=_PODPOWIEDZ_ZASILKU),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_niezdolnosc.podglad_zapisz_niezdolnosc,
            pytanie=_pytanie_zapisu,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Zapisz niezdolność",
        ),
    ),
    Operacja(
        klucz="zus.niezdolnosc_cofnij",
        nazwa="Cofnij niezdolność",
        opis="Cofa wpis niezdolności do pracy z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijNiezdolnosc,
        wykonaj=usluga_niezdolnosc.cofnij_niezdolnosc,
        pola=(
            PoleWejscia(nazwa="oswiadczenie_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Wpis można dopisać ponownie zapisem niezdolności.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_niezdolnosc.podglad_cofnij_niezdolnosc,
            pytanie=_pytanie_cofniecia,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Był"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Cofnij wpis",
        ),
    ),
    Operacja(
        klucz="zus.zawieszenie_opieka_sprawdz",
        nazwa="Zawieszenie na opiekę",
        opis="Sprawdza, czy zawieszenie na opiekę mieści się w limitach, i podaje najpóźniejszy dzień.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzOpieke,
        wykonaj=usluga_zawieszenie.zawieszenie_opieka_sprawdz,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Właściciel", wybory=_wybory_wlasciciela),
            PoleWejscia(
                nazwa="od", etykieta="Pierwszy dzień części", podpowiedz="Dzień, od którego ma trwać część."
            ),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień części"),
            PoleWejscia(nazwa="urodzenie_dziecka", etykieta="Data urodzenia dziecka"),
            PoleWejscia(nazwa="orzeczenie", etykieta="Dziecko ma orzeczenie o niepełnosprawności"),
            PoleWejscia(
                nazwa="skladki_nieprzerwane",
                etykieta="Składki płacone bez przerwy przed opieką",
                podpowiedz="Art. 6a ust. 2: składki na emerytalne i rentowe bez przerwy przed opieką.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_opieki),
    ),
)
