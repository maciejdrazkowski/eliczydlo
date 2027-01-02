"""Operacje pożyczek ze wspólnikiem: zapis, wycofanie i lista w rejestrze spółki z o.o. Żadnych reguł i SQL."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_pozyczki as usluga
from eliczydlo.moduly.cit.dane_pozyczki import (
    DodajPozyczke,
    KierunekPozyczki,
    ListaPozyczek,
    PodgladWycofaniaPozyczki,
    PokazPozyczki,
    PozyczkaWspolnika,
    WycofajPozyczke,
    WynikPozyczki,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Dostepnosc, Stan

_NAZWY_KIERUNKU = (
    (KierunekPozyczki.OD_WSPOLNIKA, "Od wspólnika"),
    (KierunekPozyczki.DLA_WSPOLNIKA, "Dla wspólnika"),
)
_OPIS_KIERUNKU = {
    KierunekPozyczki.OD_WSPOLNIKA: "od wspólnika",
    KierunekPozyczki.DLA_WSPOLNIKA: "dla wspólnika",
}


def _dzis(k: Kontekst) -> str:
    return k.zegar.dzis().isoformat()


def _dzien_pozyczki(p: DodajPozyczke) -> date:
    return p.data


def _dzien_listy(p: PokazPozyczki) -> date:
    return p.na_dzien


def _bez_blokady(_: PozyczkaWspolnika) -> str:
    return ""


def dostepnosc_spolki(k: Kontekst, dzien: date) -> Dostepnosc:
    # Formularz zapisu pokazuje odmowę zamiast pól, gdy firma na ten dzień nie jest spółką z o.o.
    if k.firma.na_dzien(dzien).forma is Forma.SPOLKA_ZOO:
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(Stan.NIE_DOTYCZY, usluga.odmowa_tylko_spolki().opis())


def _opis_pozyczki(pozyczka: PozyczkaWspolnika) -> str:
    return (
        f"{_OPIS_KIERUNKU[pozyczka.kierunek]} {pozyczka.wspolnik_nazwa} "
        f"z {_data(pozyczka.data)} na {kwota_tekst(pozyczka.kwota)} zł"
    )


def _zdanie_zapisu(w: WynikPozyczki) -> str:
    zdanie = f"Zapisano pożyczkę {_opis_pozyczki(w.pozyczka)}."
    return " ".join((zdanie, *w.uwagi))


def _zdanie_wycofania(p: PozyczkaWspolnika) -> str:
    return f"Wycofano pożyczkę {_opis_pozyczki(p)}."


def _pytanie_wycofania(p: PodgladWycofaniaPozyczki) -> str:
    return (
        f"Wycofać pożyczkę wspólnika {p.wspolnik_nazwa} z {_data(p.data)} "
        f"na {kwota_tekst(p.kwota)} zł?"
    )


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPozyczki = (
    Operacja[DodajPozyczke, WynikPozyczki, Never, Never]
    | Operacja[WycofajPozyczke, PozyczkaWspolnika, Never, PodgladWycofaniaPozyczki]
    | Operacja[PokazPozyczki, ListaPozyczek, PozyczkaWspolnika, Never]
)

OPERACJE_POZYCZKI: tuple[OperacjaPozyczki, ...] = (
    Operacja(
        klucz="cit.pozyczka_dodaj",
        nazwa="Dodaj pożyczkę",
        opis="Pożyczka od wspólnika albo dla wspólnika spółki z o.o. Zapis idzie do rejestru, a PCC osobną czynnością",
        skutek=Skutek.ZAPIS,
        polecenie=DodajPozyczke,
        wykonaj=usluga.dodaj_pozyczke,
        pola=(
            PoleWejscia(nazwa="kierunek", etykieta="Kierunek pożyczki", nazwy=_NAZWY_KIERUNKU),
            PoleWejscia(nazwa="wspolnik_nazwa", etykieta="Wspólnik"),
            PoleWejscia(
                nazwa="data",
                etykieta="Dzień zawarcia umowy",
                podpowiedz="Dzień, w którym pożyczkę zawarto. Nie może być w przyszłości.",
            ),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych z groszami"),
            PoleWejscia(
                nazwa="oprocentowana",
                etykieta="Czy pożyczka jest oprocentowana",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj pożyczkę na liście.",
        dzien=_dzien_pozyczki,
        dostepnosc=dostepnosc_spolki,
    ),
    Operacja(
        klucz="cit.pozyczka_wycofaj",
        nazwa="Wycofaj pożyczkę",
        opis="Pożyczka znika z listy i z sum, a jej zapis zostaje w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPozyczke,
        wykonaj=usluga.wycofaj_pozyczke,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer pożyczki"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Dodaj pożyczkę jeszcze raz.",
        # Wycofanie pokazuje wspólnika, datę i kwotę, zanim cokolwiek się zmieni.
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_wycofaj_pozyczke,
            pytanie=_pytanie_wycofania,
            dane=(
                KolumnaWyniku(nazwa="wspolnik_nazwa", naglowek="Wspólnik"),
                KolumnaWyniku(nazwa="data", naglowek="Data"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
            ),
            przycisk="Wycofaj pożyczkę",
        ),
    ),
    Operacja(
        klucz="cit.pozyczki",
        nazwa="Pożyczki ze wspólnikiem",
        opis="Pożyczki niewycofane na wybrany dzień z sumami według kierunku",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPozyczki,
        wykonaj=usluga.lista_pozyczek,
        pola=(PoleWejscia(nazwa="na_dzien", etykieta="Na dzień", podstaw=_dzis),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="kierunek", naglowek="Kierunek", nazwy=_NAZWY_KIERUNKU),
                KolumnaWyniku(nazwa="wspolnik_nazwa", naglowek="Wspólnik"),
                KolumnaWyniku(nazwa="data", naglowek="Data"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                # Pożyczka przeniesiona ze starego programu nie ma tej cechy, więc kolumna mówi to wprost.
                KolumnaWyniku(nazwa="oprocentowana", naglowek="Oprocentowana", brak="nie wiadomo"),
            ),
            pusto="Nie ma pożyczek ze wspólnikiem.",
            dodaj="cit.pozyczka_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="cit.pozyczka_wycofaj",
                    z_wiersza=(("id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        dzien=_dzien_listy,
        dostepnosc=dostepnosc_spolki,
        menu=Menu("Podatki spółki", 10),
    ),
)
