"""Operacja listy kopii rdzenia: kopie firmy z wpisami, celami wysyłki i powodami blokady."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_kopie
from eliczydlo.moduly.rdzen.dane import WynikWysylkiKopii
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie, StanKopii, WierszKopii
from eliczydlo.moduly.rdzen.dane_wysylka_plikow import PodgladWysylki, WyslijKopiePotwierdzona
from eliczydlo.moduly.rdzen.operacje_wysylka_plikow import (
    KOLUMNY_POTWIERDZENIA_WYSYLKI,
    stan_wysylki_kopii,
    zdanie_wysylki_kopii,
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

# Bez jawnego typu mypy nie wnioskuje typu operacji, której P zostaje Never.
type OperacjaKopii = Operacja[PokazKopie, StanKopii, WierszKopii, Never]

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R zostaje Never.
type OperacjaWysylkiKopii = Operacja[WyslijKopiePotwierdzona, WynikWysylkiKopii, Never, PodgladWysylki]

OPERACJE_KOPII: tuple[OperacjaKopii, ...] = (
    Operacja(
        klucz="rdzen.kopie",
        nazwa="Kopie ksiąg",
        opis="Kopie ksiąg z katalogu kopii, ich wpisy, cele wysyłki i powód, gdy kopii nie da się wysłać.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKopie,
        wykonaj=usluga_kopie.kopie,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa", "Plik"),
                KolumnaWyniku("wykonano", "Wykonano"),
                KolumnaWyniku("rozmiar", "Rozmiar"),
                KolumnaWyniku("na_dysku", "Na dysku"),
                KolumnaWyniku("wyslano", "Wysłano do"),
            ),
            pusto="Nie ma jeszcze kopii. Zrób pierwszą.",
            dodaj="rdzen.kopia_zrob",
            czynnosci=(
                CzynnoscWiersza(
                    "rdzen.kopia_wyslij_potwierdz", (("kopia_id", "id"),), lambda wiersz: wiersz.powod_blokady
                ),
            ),
        ),
        menu=Menu("Ustawienia", 40),
    ),
)

OPERACJE_WYSYLKI_KOPII: tuple[OperacjaWysylkiKopii, ...] = (
    Operacja(
        klucz="rdzen.kopia_wyslij_potwierdz",
        nazwa="Wyślij kopię",
        opis=(
            "Po potwierdzeniu wysyła bazę do aktywnych celów. Przy kopii bez numeru wysyła też pliki. "
            "Podgląd pokazuje cele i katalogi."
        ),
        skutek=Skutek.SIEC,
        polecenie=WyslijKopiePotwierdzona,
        wykonaj=usluga_kopie.wyslij_kopie_potwierdzona,
        pola=(PoleWejscia("kopia_id", "Numer kopii", "Puste: nowa kopia bazy."),),
        wynik=WynikKarta(zdanie_wysylki_kopii),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kopie.podglad_wyslij_kopie,
            pytanie=lambda _p: "Wysłać kopię do kopii zdalnej?",
            dane=KOLUMNY_POTWIERDZENIA_WYSYLKI,
            przycisk="Wyślij kopię",
        ),
        cofniecie="Wysłanej kopii program nie cofa u celu. Usuń ją tam ręcznie, gdy nie jest potrzebna.",
        stan_wyniku=stan_wysylki_kopii,
        odczytaj_wynik=usluga_kopie.odczytaj_wynik_kopii,
        menu=Menu("Ustawienia", 41),
    ),
)
