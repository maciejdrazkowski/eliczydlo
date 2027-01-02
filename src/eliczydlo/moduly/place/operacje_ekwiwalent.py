"""Operacje ekwiwalentu za urlop: policzenie, zapis na liście i usunięcie z listy. Formularz nie liczy, liczy usługa."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.place.dane_ekwiwalent import (
    PodgladEkwiwalentu,
    PoliczEkwiwalent,
    UsunEkwiwalent,
    ZapiszEkwiwalent,
)
from eliczydlo.moduly.place.reguly_ekwiwalent import KLUCZ_EKWIWALENT
from eliczydlo.moduly.place.usluga_ekwiwalent import (
    podglad_zapisz_ekwiwalent,
    policz_ekwiwalent,
    usun_ekwiwalent,
    zapisz_ekwiwalent,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
)
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie


def _pola_skladnikow(nazwa: str, etykieta: str) -> PoleWejscia:
    return PoleWejscia(
        nazwa=nazwa,
        etykieta=etykieta,
        pozycje=(
            PoleWejscia(nazwa="wyplacono", etykieta="Wypłacone w okresie, w złotych"),
            PoleWejscia(nazwa="dni_pracy", etykieta="Dni przepracowane w okresie"),
            PoleWejscia(nazwa="dni_obowiazujace", etykieta="Dni obowiązujące w okresie"),
        ),
    )


def _pola_polecenia() -> tuple[PoleWejscia, ...]:
    return (
        PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
        PoleWejscia(nazwa="ustanie", etykieta="Ostatni dzień pracy"),
        PoleWejscia(nazwa="godziny", etykieta="Niewykorzystane godziny urlopu"),
        PoleWejscia(nazwa="stale", etykieta="Stałe składniki za miesiąc nabycia prawa, w złotych"),
        _pola_skladnikow("zmienne", "Składniki zmienne z trzech miesięcy"),
        _pola_skladnikow("dluzsze", "Składniki za okresy dłuższe z dwunastu miesięcy"),
        PoleWejscia(
            nazwa="dni_wolne_z_rozkladu",
            etykieta="Dni wolne z rozkładu, puste znaczy liczba sobót w roku",
            nieobowiazkowe=True,
        ),
    )


def _zdanie_ekwiwalentu(o: Obliczenie) -> str:
    return f"Ekwiwalent za urlop: {kwota_tekst(o.kwota(KLUCZ_EKWIWALENT).wartosc)} zł."


def _zdanie_zapisu(lista_id: int) -> str:
    return f"Zapisano ekwiwalent na liście nr {lista_id}."


def _zdanie_usuniecia(_: None) -> str:
    return "Usunięto ekwiwalent z listy."


def _pytanie_zapisu(podglad: PodgladEkwiwalentu) -> str:
    if podglad.nowa_lista:
        return f"Założyć nową listę z wypłatą {podglad.data_wyplaty:%d.%m.%Y}?"
    return f"Wpisać ekwiwalent na listę nr {podglad.lista_id} z wypłatą {podglad.data_wyplaty:%d.%m.%Y}?"


# Formularz pokazuje wynik podglądu, zanim cokolwiek trafi do bazy.
type OperacjaEkwiwalentu = (
    Operacja[PoliczEkwiwalent, Obliczenie, Never, Never]
    | Operacja[ZapiszEkwiwalent, int, Never, PodgladEkwiwalentu]
    | Operacja[UsunEkwiwalent, None, Never, Never]
)

OPERACJE_EKWIWALENTU: tuple[OperacjaEkwiwalentu, ...] = (
    Operacja(
        klucz="place.policz_ekwiwalent",
        nazwa="Ekwiwalent za urlop",
        opis="Kwota ekwiwalentu za niewykorzystany urlop z podstawą i współczynnikiem. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczEkwiwalent,
        wykonaj=policz_ekwiwalent,
        pola=_pola_polecenia(),
        wynik=WynikKarta(zdanie=_zdanie_ekwiwalentu),
    ),
    Operacja(
        klucz="place.zapisz_ekwiwalent",
        nazwa="Zapisz ekwiwalent na liście",
        # Art. 171 § 3 KP: gdy strony od razu zawarły kolejną umowę i ustaliły późniejszy urlop, ekwiwalentu nie zapisuje się.
        opis=(
            "Ekwiwalent na roboczej liście płac z wypłatą w terminie. Gdy strony od razu zawarły kolejną umowę "
            "i ustaliły późniejszy urlop, ekwiwalentu nie zapisuj."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszEkwiwalent,
        wykonaj=zapisz_ekwiwalent,
        pola=(
            PoleWejscia(nazwa="polecenie", etykieta="Ekwiwalent", pozycje=_pola_polecenia()),
            PoleWejscia(
                nazwa="lista_id",
                etykieta="Numer listy, puste znaczy wybierz sam",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="data_wyplaty",
                etykieta="Dzień wypłaty, puste znaczy z listy",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        potwierdzenie=KrokPotwierdzenia(
            podglad=podglad_zapisz_ekwiwalent,
            pytanie=_pytanie_zapisu,
            dane=(
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota ekwiwalentu"),
                KolumnaWyniku(nazwa="lista_id", naglowek="Lista"),
                KolumnaWyniku(nazwa="data_wyplaty", naglowek="Dzień wypłaty"),
                KolumnaWyniku(nazwa="termin", naglowek="Termin ekwiwalentu"),
            ),
            przycisk="Zapisz ekwiwalent",
        ),
        cofniecie="Usuń ekwiwalent z roboczej listy, dopóki lista nie jest zatwierdzona.",
    ),
    Operacja(
        klucz="place.usun_ekwiwalent",
        nazwa="Usuń ekwiwalent z listy",
        opis="Usuwa ekwiwalent jednej umowy z roboczej listy płac.",
        skutek=Skutek.ZAPIS,
        polecenie=UsunEkwiwalent,
        wykonaj=usun_ekwiwalent,
        pola=(
            PoleWejscia(nazwa="lista_id", etykieta="Numer listy"),
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_usuniecia),
    ),
)
