"""Operacje złożeń i zdarzeń podmiotu: odnotowanie, status, cofnięcie i listy.

Złożenie DRA zmienia też księgę płatnika, a `rdzen` nie importuje `place`. Dlatego ręczna droga odmawia DRA,
a operacja `place` zapisuje je przez `zapisz_zlozenie` wraz z przychodem płatnika.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    CofnijZdarzenie,
    CofnijZlozenie,
    KanalZlozenia,
    ListaZdarzen,
    ListaZlozen,
    NoweZlozenie,
    OdnotujZlozenie,
    PodgladCofnieciaZdarzenia,
    PokazZdarzenia,
    PokazZlozenia,
    StatusZlozenia,
    WierszZdarzenia,
    WynikZlozenia,
    ZmienStatusZlozenia,
    Zlozenie,
    ZrodloZlozenia,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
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
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import WARSZAWA

KODY_ODMOW: tuple[str, ...] = ("rdzen.zlozenie_z_przyszlosci", "rdzen.zlozenie_w_placach")

_NAZWY_KANALU: tuple[tuple[Enum, str], ...] = (
    (KanalZlozenia.URZAD, "Urząd"),
    (KanalZlozenia.ZUS, "ZUS"),
    (KanalZlozenia.CEIDG, "CEIDG"),
    (KanalZlozenia.KRS, "KRS"),
    (KanalZlozenia.CRBR, "CRBR"),
    (KanalZlozenia.GUS, "GUS"),
)
_NAZWY_STATUSU: tuple[tuple[Enum, str], ...] = (
    (StatusZlozenia.WYSLANE, "Wysłane"),
    (StatusZlozenia.PRZYJETE, "Przyjęte"),
    (StatusZlozenia.ODRZUCONE, "Odrzucone"),
)
_RODZAJ_DRA = "DRA"


def _odnotuj(k: Kontekst, polecenie: OdnotujZlozenie) -> WynikZlozenia:
    _sprawdz_nie_dra(polecenie.rodzaj)
    if polecenie.dzien > k.zegar.dzis():
        raise Odmowa(
            kod="rdzen.zlozenie_z_przyszlosci",
            komunikat="Ta data jest z przyszłości.",
            co_dalej="Wpisz dzień złożenia.",
            pole="dzien",
        )
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(polecenie.dzien.year, polecenie.dzien.month, polecenie.dzien.day, tzinfo=WARSZAWA)
    zlozenie_id = usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=polecenie.kanal,
            rodzaj=polecenie.rodzaj,
            okres=polecenie.okres,
            zlozono=zlozono,
            status=polecenie.status,
            zrodlo=ZrodloZlozenia.RECZNIE,
            identyfikator=polecenie.identyfikator,
            osoba_id=usluga_osoby.osoba_wspolnika(k, polecenie.wspolnik_id),
            uwagi=polecenie.uwagi,
        ),
    )
    return WynikZlozenia(id=zlozenie_id, rodzaj=polecenie.rodzaj)


def _zmien_status(k: Kontekst, polecenie: ZmienStatusZlozenia) -> WynikZlozenia:
    stare = usluga_zlozenia.zlozenie(k, polecenie.zlozenie_id)
    _sprawdz_nie_dra(stare.rodzaj)
    nowe_id = usluga_zlozenia.zmien_status_zlozenia(k, polecenie)
    return WynikZlozenia(id=nowe_id, rodzaj=stare.rodzaj)


def _cofnij_zlozenie(k: Kontekst, polecenie: CofnijZlozenie) -> WynikZlozenia:
    cofane = usluga_zlozenia.zlozenie(k, polecenie.zlozenie_id)
    _sprawdz_nie_dra(cofane.rodzaj)
    usluga_zlozenia.cofnij_zlozenie(k, polecenie.zlozenie_id, polecenie.powod)
    return WynikZlozenia(id=cofane.id, rodzaj=cofane.rodzaj)


def _cofnij_zdarzenie(k: Kontekst, polecenie: CofnijZdarzenie) -> None:
    usluga_zlozenia.zdarzenie_do_wycofania(k, polecenie.zdarzenie_id)
    usluga_zlozenia.cofnij_zdarzenie(k, polecenie.zdarzenie_id, polecenie.powod)


def _podglad_cofniecia_zdarzenia(k: Kontekst, polecenie: CofnijZdarzenie) -> PodgladCofnieciaZdarzenia:
    usluga_zlozenia.zdarzenie_do_wycofania(k, polecenie.zdarzenie_id)
    return usluga_zlozenia.podglad_cofniecia_zdarzenia(k, polecenie)


def _sprawdz_nie_dra(rodzaj: str) -> None:
    if rodzaj == _RODZAJ_DRA:
        raise Odmowa(
            kod="rdzen.zlozenie_w_placach",
            komunikat="Złożenie DRA zmienia też księgę.",
            co_dalej="Odnotuj DRA w Więcej, Pracownicy (place.kedu_odnotuj).",
            pole="rodzaj",
        )


_KOLUMNY_ZLOZEN: tuple[KolumnaWyniku[Zlozenie], ...] = (
    KolumnaWyniku("rodzaj", "Rodzaj"),
    KolumnaWyniku("kanal", "Kanał"),
    KolumnaWyniku("okres", "Okres"),
    KolumnaWyniku("zlozono", "Złożono"),
    KolumnaWyniku("status", "Status"),
    KolumnaWyniku("identyfikator", "Identyfikator"),
)

_KOLUMNY_ZDARZEN: tuple[KolumnaWyniku[WierszZdarzenia], ...] = (
    KolumnaWyniku("nazwa", "Zdarzenie"),
    KolumnaWyniku("data", "Data"),
    KolumnaWyniku("powod_blokady", "Wycofanie"),
)

type OperacjaZlozen = (
    Operacja[OdnotujZlozenie, WynikZlozenia, Never, Never]
    | Operacja[ZmienStatusZlozenia, WynikZlozenia, Never, Never]
    | Operacja[PokazZlozenia, ListaZlozen, Zlozenie, Never]
    | Operacja[CofnijZlozenie, WynikZlozenia, Never, Never]
    | Operacja[PokazZdarzenia, ListaZdarzen, WierszZdarzenia, Never]
    | Operacja[CofnijZdarzenie, None, Never, PodgladCofnieciaZdarzenia]
)

OPERACJE_ZLOZENIA: tuple[OperacjaZlozen, ...] = (
    Operacja(
        klucz="rdzen.zlozenie_odnotuj",
        nazwa="Odnotuj złożenie",
        opis="Zapisuje ręcznie złożone pismo, deklarację albo wniosek z kanałem i dniem złożenia.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujZlozenie,
        wykonaj=_odnotuj,
        pola=(
            PoleWejscia("kanal", "Do kogo poszło pismo", nazwy=_NAZWY_KANALU),
            PoleWejscia("rodzaj", "Rodzaj, np. CIT-8, DN-1 albo wniosek"),
            PoleWejscia("okres", "Okres: RRRR, RRRR-MM, RRRR-MM-DD albo rodzaj:id", nieobowiazkowe=True),
            PoleWejscia("dzien", "Dzień złożenia"),
            PoleWejscia("status", "Status", nazwy=_NAZWY_STATUSU),
            PoleWejscia("identyfikator", "Identyfikator z potwierdzenia", nieobowiazkowe=True),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, który złożył",
                gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "uwagi",
                "Uwagi, np. papier albo e-Urząd Skarbowy",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Złożenie zostało odnotowane."),
        dzien=lambda polecenie: polecenie.dzien,
        cofa_operacja=CofaOperacja(
            operacja="rdzen.zlozenie_cofnij",
            pole_polecenia="zlozenie_id",
            pole_wyniku="id",
        ),
    ),
    Operacja(
        klucz="rdzen.zlozenie_status",
        nazwa="Zmień status złożenia",
        opis="Zmienia status czynnego złożenia. Poprzedni wiersz zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienStatusZlozenia,
        wykonaj=_zmien_status,
        pola=(
            PoleWejscia("zlozenie_id", "Numer złożenia"),
            PoleWejscia("status", "Nowy status", nazwy=_NAZWY_STATUSU),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Status złożenia został zmieniony."),
        cofniecie="Ustaw poprzedni status.",
    ),
    Operacja(
        klucz="rdzen.zlozenia",
        nazwa="Złożenia w roku",
        opis="Złożenia firmy z wybranego roku, także odrzucone, w kolejności daty.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZlozenia,
        wykonaj=usluga_zlozenia.lista_zlozen,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikLista(
            kolumny=_KOLUMNY_ZLOZEN,
            pusto="Nie ma złożeń w tym roku.",
        ),
    ),
    Operacja(
        klucz="rdzen.zlozenie_cofnij",
        nazwa="Cofnij złożenie",
        opis="Cofa odnotowane złożenie. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZlozenie,
        wykonaj=_cofnij_zlozenie,
        pola=(
            PoleWejscia("zlozenie_id", "Numer złożenia"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Złożenie zostało cofnięte."),
        cofniecie="Odnotuj złożenie jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.zdarzenia",
        nazwa="Zdarzenia firmy",
        opis="Daty zapisane dla spółki: wpis do KRS, umowa, likwidacja i pozostałe. Wycofać można tylko zdarzenie, którego nie blokuje późniejsze.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZdarzenia,
        wykonaj=usluga_zlozenia.lista_zdarzen,
        pola=(),
        wynik=WynikLista(
            kolumny=_KOLUMNY_ZDARZEN,
            pusto="Nie ma zapisanych zdarzeń.",
            czynnosci=(
                CzynnoscWiersza(
                    "rdzen.zdarzenie_cofnij",
                    (("zdarzenie_id", "id"),),
                    lambda wiersz: wiersz.powod_blokady,
                ),
            ),
        ),
        menu=Menu("Firma", 42),
    ),
    Operacja(
        klucz="rdzen.zdarzenie_cofnij",
        nazwa="Wycofaj",
        opis="Cofa zdarzenie wybrane z listy zdarzeń firmy.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZdarzenie,
        wykonaj=_cofnij_zdarzenie,
        pola=(
            PoleWejscia("zdarzenie_id", "Numer zdarzenia"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zdarzenie zostało cofnięte."),
        cofniecie="Zapisz zdarzenie jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=_podglad_cofniecia_zdarzenia,
            pytanie=lambda p: f"Cofnąć zdarzenie „{p.nazwa}” z {p.data:%d.%m.%Y}?",
            dane=(
                KolumnaWyniku("nazwa", "Zdarzenie"),
                KolumnaWyniku("data", "Data"),
            ),
            przycisk="Wycofaj zdarzenie",
        ),
    ),
)
