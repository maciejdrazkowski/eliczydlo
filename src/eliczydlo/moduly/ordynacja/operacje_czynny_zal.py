"""Operacje czynnego żalu, progu wykroczenia i widełek kary: tylko podgląd, bez zapisu i bez sieci."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_czynny_zal as usluga
from eliczydlo.moduly.ordynacja.dane_czynny_zal import (
    CzynZabroniony,
    DaneCzynnegoZalu,
    DaneProguKks,
    DaneWidelek,
    FormaZawiadomienia,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_CZYNU: tuple[tuple[Enum, str], ...] = (
    (CzynZabroniony.DEKLARACJA_LUB_KSIEGA, "Złożenie deklaracji albo przesłanie księgi"),
    (CzynZabroniony.INNY, "Inny czyn"),
)
_NAZWY_FORMY: tuple[tuple[Enum, str], ...] = (
    (FormaZawiadomienia.PISMO, "Pismo"),
    (FormaZawiadomienia.USTNIE_DO_PROTOKOLU, "Ustnie do protokołu"),
    (FormaZawiadomienia.KONTO_E_US, "Konto w e-Urzędzie Skarbowym"),
)


def _dzien_zalu(d: DaneCzynnegoZalu) -> date:
    return d.dzien


def _dzien_progu(d: DaneProguKks) -> date:
    return d.dzien_czynu


def _dzien_widelek(d: DaneWidelek) -> date:
    return d.dzien_czynu


def _zdanie_zalu(w: Obliczenie) -> str:
    skuteczny = w.ustalenie("skuteczne").wartosc is True
    droga = w.ustalenie("droga").wartosc
    if w.ustalenie("oczekuje_zaplaty").wartosc is True:
        # Art. 16 § 2 i art. 16a § 2: zapłata w terminie organu może jeszcze wystarczyć, więc stan zależy od warunku.
        termin = (
            "niezwłocznie, nie później jednak niż w terminie wyznaczonym przez organ"
            if droga == "korekta"
            else "w terminie wyznaczonym przez organ"
        )
        stan = f"skuteczny, jeśli zapłacisz całość {termin}"
    else:
        stan = "skuteczny" if skuteczny else "nieskuteczny"
    return f"Czynny żal {stan}, droga: {droga}. To wstępna ocena. O skuteczności decyduje organ."


def _zdanie_progu(w: Obliczenie) -> str:
    prog = kwota_tekst(w.kwota("prog").wartosc)
    if w.ustalenie("wykroczenie").wartosc is True:
        return f"Kwota nie przekracza progu {prog} zł. Czyn to wykroczenie skarbowe."
    return f"Kwota przekracza próg {prog} zł. Czyn nie jest wykroczeniem skarbowym."


def _zdanie_widelek(w: Obliczenie) -> str:
    grzywna = kwota_tekst(w.kwota("grzywna_od").wartosc)
    mandat = kwota_tekst(w.kwota("mandat_do").wartosc)
    wykroczenie = kwota_tekst(w.kwota("wykroczenie_od").wartosc)
    przestepstwo = kwota_tekst(w.kwota("przestepstwo_od").wartosc)
    return (
        f"Grzywna od {grzywna} zł, mandat do {mandat} zł. "
        "Przy dobrowolnym poddaniu się odpowiedzialności wpłacisz co najmniej "
        f"{wykroczenie} zł za wykroczenie albo {przestepstwo} zł za przestępstwo. "
        "Wysokość kary ustala organ albo sąd."
    )


def _widelki(k: Kontekst, d: DaneWidelek) -> Obliczenie:
    return usluga.widelki_kary(k, d.dzien_czynu)


OPERACJE_CZYNNY_ZAL: tuple[
    Operacja[DaneCzynnegoZalu, Obliczenie, Never, Never]
    | Operacja[DaneProguKks, Obliczenie, Never, Never]
    | Operacja[DaneWidelek, Obliczenie, Never, Never],
    ...,
] = (
    Operacja(
        klucz="ordynacja.czynny_zal",
        nazwa="Czynny żal przy czynie z Kodeksu karnego skarbowego",
        opis="Sprawdza, czy korekta albo zawiadomienie chroni przed karą, i podaje drogę. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneCzynnegoZalu,
        wykonaj=usluga.czynny_zal,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zawiadomienia albo korekty"),
            PoleWejscia(nazwa="czyn", etykieta="Rodzaj czynu", nazwy=_NAZWY_CZYNU),
            PoleWejscia(nazwa="zlozono_korekte", etykieta="Złożono korektę"),
            PoleWejscia(
                nazwa="korekta_prawnie_skuteczna",
                etykieta="Korekta jest prawnie skuteczna",
                podpowiedz="Nie w czasie kontroli, postępowania ani po decyzji. Sprawdź prawo do korekty.",
            ),
            PoleWejscia(
                nazwa="wszczeto_postepowanie",
                etykieta="Przed korektą wszczęto postępowanie przygotowawcze",
            ),
            PoleWejscia(
                nazwa="ujawniono_w_postepowaniu",
                etykieta="Czyn ujawniono w toczącym się postępowaniu przygotowawczym",
            ),
            PoleWejscia(nazwa="organ_wiedzial", etykieta="Organ miał już wyraźnie udokumentowaną wiadomość o czynie"),
            PoleWejscia(nazwa="rozpoczeto_czynnosci", etykieta="Organ rozpoczął czynności służbowe albo kontrolę"),
            PoleWejscia(
                nazwa="czynnosci_bez_podstaw",
                etykieta="Te czynności nie dostarczyły podstaw do wszczęcia postępowania",
            ),
            PoleWejscia(
                nazwa="ujawnia_istotne_okolicznosci",
                etykieta="Zawiadomienie ujawnia istotne okoliczności czynu",
            ),
            PoleWejscia(
                nazwa="forma",
                etykieta="Forma zawiadomienia",
                podpowiedz="Puste, gdy zawiadomienia nie złożono.",
                nazwy=_NAZWY_FORMY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="organ_finansowy", etykieta="Zawiadomienie idzie do organu finansowego"),
            PoleWejscia(nazwa="uszczuplenie", etykieta="Kwota uszczuplenia, w złotych z groszami"),
            PoleWejscia(
                nazwa="zaplacono_w_terminie_organu",
                etykieta="Należność zapłacono w terminie wyznaczonym przez organ",
            ),
            PoleWejscia(
                nazwa="termin_organu_minal",
                etykieta="Termin wyznaczony przez organ już minął",
                podpowiedz="Wpisz nie, gdy organ jeszcze nie wyznaczył terminu albo termin trwa.",
            ),
            PoleWejscia(
                nazwa="wylaczony_sprawca",
                etykieta="Sprawca wyłączony z czynnego żalu",
                podpowiedz="Kierował czynem, nakłaniał do niego albo zorganizował grupę (art. 16 § 6).",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zalu),
        dzien=_dzien_zalu,
    ),
    Operacja(
        klucz="ordynacja.prog_wykroczenia",
        nazwa="Próg wykroczenia skarbowego",
        opis="Porównuje kwotę czynu z progiem pięciokrotności płacy minimalnej z dnia czynu. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneProguKks,
        wykonaj=usluga.prog_wykroczenia,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Kwota uszczuplenia albo wartość przedmiotu, w złotych z groszami"),
            PoleWejscia(nazwa="dzien_czynu", etykieta="Dzień czynu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_progu),
        dzien=_dzien_progu,
    ),
    Operacja(
        klucz="ordynacja.widelki_kary",
        nazwa="Widełki kary za czyn skarbowy",
        opis=(
            "Podaje grzywnę, mandat i najniższe wpłaty za wykroczenie i przestępstwo według płacy minimalnej "
            "z dnia czynu. Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=DaneWidelek,
        wykonaj=_widelki,
        pola=(PoleWejscia(nazwa="dzien_czynu", etykieta="Dzień czynu"),),
        wynik=WynikKarta(zdanie=_zdanie_widelek),
        dzien=_dzien_widelek,
    ),
)
