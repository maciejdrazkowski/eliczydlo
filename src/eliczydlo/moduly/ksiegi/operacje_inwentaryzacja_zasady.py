"""Operacje zasad inwentaryzacji: odczyt, czy wolno odstąpić od inwentaryzacji. Nic nie zapisuje."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import DaneOdstapienia, Odstapienie
from eliczydlo.moduly.ksiegi.reguly_inwentaryzacja import WYBOR_ODSTAPIENIE
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_ODSTAPIENIA = (
    (Odstapienie.POLACZENIE_LUB_PODZIAL, "Połączenie albo podział jednostek"),
    (Odstapienie.ZAWIESZENIE, "Zawieszenie działalności"),
)


def _zdanie_odstapienia(w: Obliczenie) -> str:
    if w.ustalenie("wolno_odstapic").wartosc is True:
        return "Od inwentaryzacji można odstąpić przy tych danych. Ustalenie zapisane w śladzie obliczenia."
    return "Od inwentaryzacji nie można odstąpić przy tych danych. Wypisany powód jest w śladzie obliczenia."


def _odstapienie(k: Kontekst, p: DaneOdstapienia) -> Obliczenie:
    # Polecenie nie ma daty, więc przepisy i cechy firmy bierze się na dzień dzisiejszy.
    dzien = k.zegar.dzis()
    return policz(WYBOR_ODSTAPIENIE, p, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


type OperacjaZasad = Operacja[DaneOdstapienia, Obliczenie, Never, Never]

OPERACJE: tuple[OperacjaZasad, ...] = (
    Operacja(
        klucz="ksiegi.inwentaryzacja_odstapienie",
        nazwa="Odstąpienie od inwentaryzacji",
        opis="Czy wolno odstąpić od inwentaryzacji przy połączeniu, podziale albo zawieszeniu. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneOdstapienia,
        wykonaj=_odstapienie,
        pola=(
            PoleWejscia(nazwa="powod", etykieta="Powód odstąpienia", nazwy=_NAZWY_ODSTAPIENIA),
            PoleWejscia(nazwa="umowa_pisemna", etykieta="Czy strony zawarły pisemną umowę o odstąpieniu"),
            PoleWejscia(nazwa="zawieszona_caly_rok", etykieta="Czy działalność była zawieszona cały rok obrotowy"),
            PoleWejscia(
                nazwa="odpisy_lub_inne_zdarzenia",
                etykieta="Czy jednostka dokonuje odpisów albo wystąpiły inne zdarzenia majątkowe lub finansowe",
            ),
        ),
        wynik=WynikKarta(_zdanie_odstapienia),
    ),
)
