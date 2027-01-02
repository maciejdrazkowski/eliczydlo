"""Operacje kary za fakturę poza KSeF i dodatkowego zobowiązania nabywcy. Tylko odczyt, bez zapisu i bez sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.faktury import usluga_skutki as usluga
from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_skutki import Naruszenie, PoliczKare, PoliczSankcje
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_NARUSZENIA = (
    (Naruszenie.NIE_WYSTAWIONO_W_KSEF, "Faktury nie wystawiono w KSeF"),
    (Naruszenie.NIEZGODNIE_ZE_WZOREM, "Wystawiono niezgodnie ze wzorem"),
    (Naruszenie.NIE_PRZESLANO_W_TERMINIE, "Nie przesłano do KSeF w terminie"),
)

_NAZWY_SPOSOBU = (
    (SposobWystawienia.KSEF, "Wystawiono w KSeF"),
    (SposobWystawienia.OFFLINE24, "Offline24"),
    (SposobWystawienia.NIEDOSTEPNOSC, "Niedostępność KSeF"),
    (SposobWystawienia.AWARIA, "Awaria KSeF"),
    (SposobWystawienia.AWARIA_CALKOWITA, "Awaria całkowita KSeF"),
    (SposobWystawienia.POZA_KSEF, "Wystawiono poza KSeF"),
)


def _zdanie_kary(ob: Obliczenie) -> str:
    zdanie = f"Najwyższa kara: {kwota_tekst(ob.kwota('gorna_granica').wartosc)} zł."
    termin = ob.termin("faktury.zaplata_kary")
    if termin is not None:
        zdanie += f" Zapłata do {termin.dzien:%d.%m.%Y}."
    return zdanie


def _zdanie_sankcji(ob: Obliczenie) -> str:
    kwota = ob.kwota("dodatkowe_zobowiazanie").wartosc
    zdanie = f"Dodatkowe zobowiązanie podatkowe: {kwota_tekst(kwota)} zł."
    if kwota > 0:
        zdanie += " Urząd może zaokrąglić tę kwotę."
    return zdanie


def _dzien_kary(p: PoliczKare) -> date:
    return p.dzien


def _dzien_sankcji(p: PoliczSankcje) -> date:
    return p.dzien


type OperacjaSkutku = Operacja[PoliczKare, Obliczenie, Never, Never] | Operacja[PoliczSankcje, Obliczenie, Never, Never]

OPERACJE: tuple[OperacjaSkutku, ...] = (
    Operacja(
        klucz="faktury.kara_oblicz",
        nazwa="Kara za fakturę poza KSeF",
        opis=(
            "Liczy najwyższą karę za fakturę wystawioną poza KSeF i termin zapłaty po doręczeniu decyzji. "
            "Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PoliczKare,
        wykonaj=usluga.kara_oblicz,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień naruszenia",
                podpowiedz="Przy niedosłaniu faktury dzień po terminie.",
            ),
            PoleWejscia(nazwa="naruszenie", etykieta="Rodzaj naruszenia", nazwy=_NAZWY_NARUSZENIA),
            PoleWejscia(nazwa="sposob", etykieta="Sposób wystawienia faktury", nazwy=_NAZWY_SPOSOBU),
            PoleWejscia(nazwa="podatek", etykieta="Podatek wykazany na fakturze w złotych z groszami"),
            PoleWejscia(nazwa="naleznosc", etykieta="Należność ogółem na fakturze w złotych z groszami"),
            PoleWejscia(
                nazwa="doreczono_decyzje",
                etykieta="Dzień doręczenia decyzji o karze",
                podpowiedz="Bez decyzji zostaw puste.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kary),
        dzien=_dzien_kary,
    ),
    Operacja(
        klucz="faktury.sankcja_oblicz",
        nazwa="Dodatkowe zobowiązanie nabywcy za paragon bez numeru",
        opis=(
            "Liczy dodatkowe zobowiązanie podatkowe za fakturę do paragonu bez numeru identyfikacyjnego. "
            "Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PoliczSankcje,
        wykonaj=usluga.sankcja_oblicz,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień ujęcia faktury w ewidencji VAT",
            ),
            PoleWejscia(
                nazwa="naruszenie",
                etykieta="Faktura do paragonu bez numeru identyfikacyjnego była ujęta w ewidencji",
            ),
            PoleWejscia(nazwa="podatek", etykieta="Podatek wykazany na fakturze w złotych z groszami"),
            PoleWejscia(
                nazwa="odpowiada_karnie",
                etykieta="Osoba fizyczna odpowiada karnie za ten sam czyn",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_sankcji),
        dzien=_dzien_sankcji,
    ),
)
