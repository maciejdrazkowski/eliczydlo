"""Operacje podatku u źródła: wypłata z poborem, storno, lista wypłat roku i rezydencja odbiorcy."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_rezydencja, usluga_zrodlo
from eliczydlo.moduly.cit.dane_zrodlo import (
    CofnietaWyplata,
    ListaWyplat,
    PodstawaPreferencji,
    PozycjaWyplaty,
    StornujWyplate,
    TytulWyplaty,
    WyplacZrodlo,
    WyplatyZrodla,
    ZapiszRezydencje,
    ZapisanaRezydencja,
    ZapisanaWyplata,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista

_NAZWY_TYTULU = (
    (TytulWyplaty.ODSETKI_I_LICENCJE, "Odsetki albo licencja"),
    (TytulWyplaty.WIDOWISKA_I_SPORT, "Widowisko albo sport"),
    (TytulWyplaty.USLUGI_NIEMATERIALNE, "Usługi niematerialne"),
    (TytulWyplaty.DYWIDENDA, "Dywidenda"),
    (TytulWyplaty.ZYSKI_KAPITALOWE_RAJ, "Zyski kapitałowe albo raj podatkowy"),
)
_NAZWY_PREFERENCJI = (
    (PodstawaPreferencji.BRAK, "Brak umowy albo zwolnienia"),
    (PodstawaPreferencji.UMOWA, "Stawka z umowy o unikaniu podwójnego opodatkowania"),
    (PodstawaPreferencji.ZWOLNIENIE, "Zwolnienie z art. 21 ust. 3 albo art. 22 ust. 4"),
)

def _zdanie_wyplaty(w: ZapisanaWyplata) -> str:
    return (
        f"Zapisano wypłatę: podstawa {w.podstawa} zł, podatek {w.podatek} zł, do wypłaty {w.do_wyplaty} zł. "
        f"Podatek wpłać do {w.termin:%d.%m.%Y}."
    )


def _zdanie_storna(w: CofnietaWyplata) -> str:
    return f"Cofnięto wypłatę {w.wyplata_id}. Wypłata zostaje w dzienniku."


def _zdanie_rezydencji(w: ZapisanaRezydencja) -> str:
    return f"Zapisano certyfikat rezydencji kraju {w.kraj}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZrodla = (
    Operacja[WyplacZrodlo, ZapisanaWyplata, Never, Never]
    | Operacja[StornujWyplate, CofnietaWyplata, Never, Never]
    | Operacja[WyplatyZrodla, ListaWyplat, PozycjaWyplaty, Never]
    | Operacja[ZapiszRezydencje, ZapisanaRezydencja, Never, Never]
)

OPERACJE_ZRODLA: tuple[OperacjaZrodla, ...] = (
    Operacja(
        klucz="cit.wyplata_zrodlo_dodaj",
        nazwa="Zapisz wypłatę z podatkiem u źródła",
        opis="Liczy podatek od wypłaty spółki i zapisuje ją. Kwota w walucie przelicza się kursem NBP z dnia przed wypłatą",
        skutek=Skutek.ZAPIS,
        polecenie=WyplacZrodlo,
        wykonaj=usluga_zrodlo.zapisz_wyplate,
        pola=(
            PoleWejscia(nazwa="kontrahent_id", etykieta="Numer kontrahenta"),
            PoleWejscia(nazwa="tytul", etykieta="Tytuł wypłaty", nazwy=_NAZWY_TYTULU),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wypłaty"),
            PoleWejscia(nazwa="waluta", etykieta="Waluta, PLN albo kod NBP"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w walucie wypłaty"),
            PoleWejscia(nazwa="preferencja", etykieta="Podstawa niższej stawki", nazwy=_NAZWY_PREFERENCJI),
            PoleWejscia(nazwa="stawka_umowna", etykieta="Stawka z umowy", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="wyplacono_poza_programem",
                etykieta="Suma wypłat tego odbiorcy w roku sprzed programu, także 0",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wyplaty),
        cofniecie="Cofnij wypłatę operacją storna. Wpis zostaje w dzienniku.",
    ),
    Operacja(
        klucz="cit.wyplata_zrodlo_storno",
        nazwa="Cofnij wypłatę z podatkiem u źródła",
        opis="Cofnięcie zostawia wypłatę w dzienniku i zdejmuje ją z sumy odbiorcy w roku",
        skutek=Skutek.ZAPIS,
        polecenie=StornujWyplate,
        wykonaj=usluga_zrodlo.stornuj_wyplate,
        pola=(
            PoleWejscia(nazwa="wyplata_id", etykieta="Numer wypłaty"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_storna),
    ),
    Operacja(
        klucz="cit.wyplaty_zrodlo",
        nazwa="Wypłaty z podatkiem u źródła",
        opis="Wypłaty spółki w roku podatkowym z podatkiem i kwotą do wypłaty",
        skutek=Skutek.ODCZYT,
        polecenie=WyplatyZrodla,
        wykonaj=usluga_zrodlo.wyplaty_roku,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień wypłaty"),
                KolumnaWyniku(nazwa="kontrahent_id", naglowek="Kontrahent"),
                KolumnaWyniku(nazwa="tytul", naglowek="Tytuł", nazwy=_NAZWY_TYTULU),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek"),
            ),
            pusto="Nie ma wypłat z podatkiem u źródła w tym roku.",
        ),
    ),
    Operacja(
        klucz="cit.rezydencja_zapisz",
        nazwa="Zapisz certyfikat rezydencji odbiorcy",
        opis="Kraj i daty certyfikatu dla kontrahenta albo osoby. Czy certyfikat obowiązuje, liczy reguła przy wypłacie",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRezydencje,
        wykonaj=usluga_rezydencja.zapisz,
        pola=(
            PoleWejscia(nazwa="kontrahent_id", etykieta="Numer kontrahenta", nieobowiazkowe=True),
            PoleWejscia(nazwa="osoba_id", etykieta="Numer osoby", nieobowiazkowe=True),
            PoleWejscia(nazwa="kraj", etykieta="Kraj certyfikatu, dwie litery"),
            PoleWejscia(nazwa="certyfikat_od", etykieta="Certyfikat wydany dnia", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="certyfikat_do",
                etykieta="Certyfikat ważny do, puste gdy bez okresu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zmiana_siedziby_od", etykieta="Zmiana siedziby od", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rezydencji),
        cofniecie="Zapisz certyfikat jeszcze raz z poprawnymi datami.",
    ),
)
