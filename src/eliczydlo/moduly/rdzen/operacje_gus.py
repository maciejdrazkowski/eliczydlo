"""Operacje danych z REGON: pobranie danych podmiotu i wybór rejestru kontrahentów. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never
from urllib.parse import urlencode

from eliczydlo.moduly.rdzen import usluga_gus
from eliczydlo.moduly.rdzen.dane_gus import DaneZRejestru, PobierzZRejestru, UstawZrodloGus
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.porty import SrodowiskoRegon


def adres_dodania(dane: DaneZRejestru) -> str:
    """Formularz dodania kontrahenta z danymi z rejestru. Zapis zatwierdza użytkownik, nie pobranie."""
    parametry = urlencode(
        {"kraj": "PL", "nip": dane.nip, "nazwa": dane.nazwa or "", "adres": dane.adres or ""},
    )
    return f"/op/rdzen/kontrahent_dodaj?{parametry}"


def _zdanie_pobrania(dane: DaneZRejestru) -> str:
    return " ".join(("Dane pobrano z rejestru REGON. Niczego nie zapisano.", *dane.uwagi))


type OperacjaGus = (
    Operacja[PobierzZRejestru, DaneZRejestru, Never, Never]
    | Operacja[UstawZrodloGus, None, Never, Never]
)

OPERACJE_GUS: tuple[OperacjaGus, ...] = (
    Operacja(
        klucz="rdzen.kontrahent_pobierz",
        nazwa="Pobierz dane kontrahenta z REGON",
        opis="Pobiera nazwę, adres i REGON podmiotu po NIP-ie z rejestru REGON. Niczego nie zapisuje.",
        skutek=Skutek.SIEC,
        polecenie=PobierzZRejestru,
        wykonaj=usluga_gus.dane_z_rejestru,
        pola=(PoleWejscia("nip", "NIP"),),
        wynik=WynikKarta(
            zdanie=_zdanie_pobrania,
            pola=(
                KolumnaWyniku("nazwa", "Nazwa"),
                KolumnaWyniku("adres", "Adres"),
                KolumnaWyniku("regon", "REGON"),
                KolumnaWyniku("zakonczona", "Zakończona"),
                KolumnaWyniku("nip", "Dodaj kontrahenta", adres=adres_dodania),
            ),
        ),
        cofniecie="Pobranie niczego nie zapisuje.",
    ),
    Operacja(
        klucz="rdzen.gus_zrodlo",
        nazwa="Dane kontrahentów z GUS",
        opis="Wybiera rejestr, z którego program pobiera dane kontrahentów: prawdziwy albo próbny.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawZrodloGus,
        wykonaj=usluga_gus.ustaw_zrodlo_gus,
        pola=(
            PoleWejscia(
                "srodowisko",
                "Rejestr",
                nazwy=((SrodowiskoRegon.PRAWDZIWE, "prawdziwe"), (SrodowiskoRegon.PROBNE, "próbne")),
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Rejestr danych z GUS zapisano."),
        cofniecie="Ustaw poprzednią wartość.",
        menu=Menu("Ustawienia", 60),
    ),
)
