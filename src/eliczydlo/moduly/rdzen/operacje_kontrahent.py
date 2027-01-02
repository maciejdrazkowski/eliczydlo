"""Operacje kartoteki kontrahentów: lista, dodanie, zmiana, wycofanie i przywrócenie. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_kontrahent
from eliczydlo.moduly.rdzen.dane_kontrahent import (
    DodajKontrahenta,
    Kontrahent,
    ListaKontrahentow,
    PokazKontrahentow,
    PrzywrocKontrahenta,
    WycofajKontrahenta,
    ZmienKontrahenta,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)


def _bez_blokady(_: Kontrahent) -> str:
    return ""


def _blokada_wycofania(kontrahent: Kontrahent) -> str:
    return "Kontrahent jest już wycofany." if kontrahent.wycofany else ""


def _blokada_przywrocenia(kontrahent: Kontrahent) -> str:
    return "" if kontrahent.wycofany else "Kontrahent nie jest wycofany."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKontrahenta = (
    Operacja[PokazKontrahentow, ListaKontrahentow, Kontrahent, Never]
    | Operacja[DodajKontrahenta, int, Never, Never]
    | Operacja[ZmienKontrahenta, None, Never, Never]
    | Operacja[WycofajKontrahenta, None, Never, Never]
    | Operacja[PrzywrocKontrahenta, None, Never, Never]
)

OPERACJE_KONTRAHENTOW: tuple[OperacjaKontrahenta, ...] = (
    Operacja(
        klucz="rdzen.kontrahenci",
        nazwa="Kontrahenci",
        opis="Kartoteka kontrahentów do podpowiedzi przy fakturach i dekretach. Szuka po nazwie i identyfikatorze.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKontrahentow,
        wykonaj=usluga_kontrahent.kontrahenci,
        pola=(PoleWejscia("z_wycofanymi", "Pokaż też wycofanych"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa", "Nazwa"),
                KolumnaWyniku("identyfikator", "Identyfikator"),
                KolumnaWyniku("adres", "Adres"),
            ),
            pusto="Nie ma jeszcze kontrahentów.",
            dodaj="rdzen.kontrahent_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="rdzen.kontrahent_zmien",
                    # Formularz zmiany pokazuje zapisane dane, żeby zapis bez zmiany nie kasował adresu ani powiązania
                    z_wiersza=(
                        ("id", "id"),
                        ("nazwa", "nazwa"),
                        ("adres", "adres"),
                        ("powiazany", "powiazany"),
                    ),
                    blokada=_bez_blokady,
                ),
                CzynnoscWiersza(
                    operacja="rdzen.kontrahent_wycofaj",
                    z_wiersza=(("id", "id"),),
                    blokada=_blokada_wycofania,
                ),
                CzynnoscWiersza(
                    operacja="rdzen.kontrahent_przywroc",
                    z_wiersza=(("id", "id"),),
                    blokada=_blokada_przywrocenia,
                ),
            ),
            szukaj=("nazwa", "identyfikator"),
        ),
        menu=Menu("Kontrahenci", 10),
    ),
    Operacja(
        klucz="rdzen.kontrahent_dodaj",
        nazwa="Dodaj kontrahenta",
        opis="Dodaje kontrahenta z NIP-em, numerem zagranicznym albo jako osobę bez numeru.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajKontrahenta,
        wykonaj=usluga_kontrahent.dodaj_kontrahenta,
        pola=(
            PoleWejscia("nip", "NIP", "Tylko dla kraju PL.", nieobowiazkowe=True),
            PoleWejscia("kraj", "Kraj", "Dwie litery, np. PL albo DE."),
            PoleWejscia(
                "numer_zagraniczny",
                "Numer zagraniczny",
                "Dla kraju innego niż PL.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("nazwa", "Nazwa", nieobowiazkowe=True),
            PoleWejscia("adres", "Adres", nieobowiazkowe=True),
            PoleWejscia("powiazany", "Czy podmiot powiązany", "Zostaw puste, gdy nie wiesz.", nieobowiazkowe=True),
            PoleWejscia(
                "bez_numeru",
                "Osoba prywatna bez numeru",
                "Tak: tylko gdy dekret wymaga wskazania kontrahenta. Wtedy NIP i numer zagraniczny zostają puste.",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _id: "Kontrahent został dodany."),
        cofniecie="Wycofaj kontrahenta.",
    ),
    Operacja(
        klucz="rdzen.kontrahent_zmien",
        nazwa="Zmień kontrahenta",
        opis="Zmienia nazwę, adres i powiązanie kontrahenta. Numeru nie zmienia się.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienKontrahenta,
        wykonaj=usluga_kontrahent.zmien_kontrahenta,
        pola=(
            PoleWejscia("id", "Numer kontrahenta"),
            PoleWejscia("nazwa", "Nazwa", nieobowiazkowe=True),
            PoleWejscia("adres", "Adres", nieobowiazkowe=True),
            PoleWejscia("powiazany", "Czy podmiot powiązany", "Zostaw puste, gdy nie wiesz.", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Dane kontrahenta zostały zapisane."),
        cofniecie="Zapisz poprzednie dane.",
    ),
    Operacja(
        klucz="rdzen.kontrahent_wycofaj",
        nazwa="Wycofaj kontrahenta",
        opis="Wycofuje kontrahenta z kartoteki. Zapis zostaje, a kontrahent nie jest podpowiadany w nowych wpisach.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajKontrahenta,
        wykonaj=usluga_kontrahent.wycofaj_kontrahenta,
        pola=(PoleWejscia("id", "Numer kontrahenta"),),
        wynik=WynikKarta(zdanie=lambda _nic: "Kontrahent został wycofany."),
        cofniecie="Przywróć kontrahenta.",
    ),
    Operacja(
        klucz="rdzen.kontrahent_przywroc",
        nazwa="Przywróć kontrahenta",
        opis="Przywraca kontrahenta wycofanego z kartoteki.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzywrocKontrahenta,
        wykonaj=usluga_kontrahent.przywroc_kontrahenta,
        pola=(PoleWejscia("id", "Numer kontrahenta"),),
        wynik=WynikKarta(zdanie=lambda _nic: "Kontrahent został przywrócony."),
        cofniecie="Wycofaj kontrahenta.",
    ),
)
