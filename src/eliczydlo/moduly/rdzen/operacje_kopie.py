"""Operacja listy kopii rdzenia: kopie firmy z wpisami, celami wysyłki i powodami blokady."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_kopie
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie, StanKopii, WierszKopii
from eliczydlo.operacje.deklaracja import CzynnoscWiersza, KolumnaWyniku, Menu, Operacja, Skutek, WynikLista

# Bez jawnego typu mypy nie wnioskuje typu operacji, której P zostaje Never.
type OperacjaKopii = Operacja[PokazKopie, StanKopii, WierszKopii, Never]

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
                CzynnoscWiersza("rdzen.kopia_wyslij", (("kopia_id", "id"),), lambda wiersz: wiersz.powod_blokady),
            ),
        ),
        menu=Menu("Ustawienia", 40),
    ),
)
