"""Operacje wakacji składkowych: wniosek, rozstrzygnięcie ZUS i cofnięcie wpisu."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_wakacje_wniosek
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu
from eliczydlo.moduly.zus.dane_wakacje import (
    CofnijWakacje,
    RozstrzygnijWakacje,
    WniosekWakacji,
    WynikWniosku,
    ZapisaneRozstrzygniecie,
    ZapisanyWniosek,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# O wakacjach składa wniosek płatnik: właściciel albo wspólnik spółki cywilnej.
_ROLE_PLATNIKA = (Rola.WLASCICIEL, Rola.WSPOLNIK)

_WYNIKI = ((WynikWniosku.PRZYZNANE, "Przyznane"), (WynikWniosku.ODMOWA, "Odmowa"))


def _wybory_platnika(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_PLATNIKA
    )


def _zdanie_wniosku(w: ZapisanyWniosek) -> str:
    return f"Zapisano wniosek o wakacje składkowe za {w.miesiac.od:%m.%Y} (wpis {w.oswiadczenie_id})."


def _pytanie_wniosku(p: SkutekZapisu) -> str:
    return f"Zapisać wniosek o wakacje składkowe? Będzie: {p.po}"


def _zdanie_rozstrzygniecia(w: ZapisaneRozstrzygniecie) -> str:
    return f"Zapisano rozstrzygnięcie ZUS za {w.miesiac.od:%m.%Y} (wpis {w.oswiadczenie_id})."


def _pytanie_rozstrzygniecia(p: SkutekZapisu) -> str:
    return f"Zapisać rozstrzygnięcie ZUS? Będzie: {p.po}"


def _zdanie_cofniecia(_: None) -> str:
    return "Cofnięto wpis o wakacjach składkowych."


def _pytanie_cofniecia(p: SkutekZapisu) -> str:
    return f"Cofnąć wpis o wakacjach? Będzie: {p.po}"


type OperacjaWakacji = (
    Operacja[WniosekWakacji, ZapisanyWniosek, Never, SkutekZapisu]
    | Operacja[RozstrzygnijWakacje, ZapisaneRozstrzygniecie, Never, SkutekZapisu]
    | Operacja[CofnijWakacje, None, Never, SkutekZapisu]
)

OPERACJE: tuple[OperacjaWakacji, ...] = (
    Operacja(
        klucz="zus.wakacje_wniosek",
        nazwa="Wniosek o wakacje składkowe",
        opis="Zapisuje wniosek o zwolnienie z E, R i W za jeden miesiąc i liczy, ile składek się zwalnia.",
        skutek=Skutek.ZAPIS,
        polecenie=WniosekWakacji,
        wykonaj=usluga_wakacje_wniosek.zapisz_wniosek_wakacji,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Płatnik", wybory=_wybory_platnika),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc zwolnienia"),
            PoleWejscia(
                nazwa="zlozono", etykieta="Data złożenia wniosku",
                podpowiedz="Wniosek składa się w miesiącu przed miesiącem zwolnienia.",
            ),
            PoleWejscia(
                nazwa="przychod_rok_1", etykieta="Przychód z działalności w roku przed rokiem wniosku",
                podpowiedz="Cała działalność, także prowadzona poza programem.",
            ),
            PoleWejscia(
                nazwa="przychod_rok_2", etykieta="Przychód z działalności w roku wcześniejszym",
                podpowiedz="Wpisz 0, jeśli nie osiągnięto przychodu.",
            ),
            PoleWejscia(
                nazwa="dla_bylego_pracodawcy", etykieta="Działalność dla byłego pracodawcy",
                podpowiedz="Odpowiedz tak albo nie.",
            ),
            PoleWejscia(
                nazwa="de_minimis_wolne", etykieta="Wolny limit pomocy de minimis (zł)",
                podpowiedz="Limit z zaświadczenia o pomocy de minimis.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wniosku),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wakacje_wniosek.podglad_zapisz_wniosek,
            pytanie=_pytanie_wniosku,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Zapisz wniosek",
        ),
    ),
    Operacja(
        klucz="zus.wakacje_rozstrzygnij",
        nazwa="Rozstrzygnięcie ZUS o wakacjach",
        opis="Zapisuje, co ZUS zrobił z wnioskiem: przyznał z chorobowym, bez chorobowego albo odmówił.",
        skutek=Skutek.ZAPIS,
        polecenie=RozstrzygnijWakacje,
        wykonaj=usluga_wakacje_wniosek.rozstrzygnij_wakacje,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Płatnik", wybory=_wybory_platnika),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc zwolnienia"),
            PoleWejscia(nazwa="wynik", etykieta="Rozstrzygnięcie", nazwy=_WYNIKI),
            PoleWejscia(nazwa="data", etykieta="Data rozstrzygnięcia"),
            PoleWejscia(
                nazwa="chorobowe_zwolnione", etykieta="Zwolnienie obejmuje chorobowe",
                podpowiedz="Tylko przy przyznaniu: ZUS zwolnił też składkę chorobową.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rozstrzygniecia),
        cofniecie="Rozstrzygnięcia ZUS nie cofa się w urzędzie. Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wakacje_wniosek.podglad_rozstrzygnij_wakacje,
            pytanie=_pytanie_rozstrzygniecia,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Zapisz rozstrzygnięcie",
        ),
    ),
    Operacja(
        klucz="zus.wakacje_cofnij",
        nazwa="Cofnij wakacje składkowe",
        opis="Cofa wpis o wakacjach za miesiąc: rozstrzygnięcie i wniosek. W ZUS rozstrzygniętego wniosku nie cofa się.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWakacje,
        wykonaj=usluga_wakacje_wniosek.cofnij_wakacje,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Płatnik", wybory=_wybory_platnika),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc zwolnienia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Wpis można dopisać ponownie zapisem wniosku.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wakacje_wniosek.podglad_cofnij_wakacje,
            pytanie=_pytanie_cofniecia,
            dane=(KolumnaWyniku(nazwa="przed", naglowek="Było"), KolumnaWyniku(nazwa="po", naglowek="Będzie")),
            przycisk="Cofnij wpis",
        ),
    ),
)
