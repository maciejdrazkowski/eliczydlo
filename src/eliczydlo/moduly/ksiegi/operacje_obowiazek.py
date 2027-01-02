"""Operacja obowiązku prowadzenia ksiąg: karta odczytu dostępna każdej firmie. Bez reguł i SQL."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ksiegi import usluga_obowiazek
from eliczydlo.moduly.ksiegi.dane_obowiazek import SprawdzObowiazekKsiag
from eliczydlo.moduly.ksiegi.reguly_obowiazek import KLUCZ_ZAWIADOMIENIA
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy

# Pola przychodów dotyczą tylko JDG i spółki cywilnej, bo spółka z o.o. prowadzi księgi bez progu.
_GDY_OSOBY = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA))


def _dzien(p: SprawdzObowiazekKsiag) -> date:
    return p.rok_od


def _zdanie(o: Obliczenie) -> str:
    if o.ustalenie("ksiegi_obowiazkowe").wartosc is True:
        return "Firma ma obowiązek prowadzenia ksiąg rachunkowych."
    zawiadomienie = o.termin(KLUCZ_ZAWIADOMIENIA)
    if o.ustalenie("ksiegi_dobrowolne").wartosc is True and zawiadomienie is not None:
        return f"Firma może prowadzić księgi dobrowolnie. Zawiadomienie do {zawiadomienie.dzien:%d.%m.%Y}."
    return "Firma nie ma obowiązku prowadzenia ksiąg rachunkowych."


OPERACJE: tuple[Operacja[SprawdzObowiazekKsiag, Obliczenie, Never, Never], ...] = (
    Operacja(
        klucz="ksiegi.obowiazek_ksiag",
        nazwa="Obowiązek prowadzenia ksiąg",
        opis="Czy firma musi prowadzić księgi rachunkowe od roku obrotowego, a jeśli nie, czy może prowadzić je dobrowolnie",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzObowiazekKsiag,
        wykonaj=usluga_obowiazek.obowiazek_ksiag,
        pola=(
            PoleWejscia(nazwa="rok_od", etykieta="Pierwszy dzień roku obrotowego"),
            PoleWejscia(
                nazwa="przychody_ze_sprzedazy",
                etykieta="Przychody netto ze sprzedaży za poprzedni rok obrotowy",
                gdy=_GDY_OSOBY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przychody_podatkowe",
                etykieta="Przychody z art. 14 PIT za poprzedni rok podatkowy",
                gdy=_GDY_OSOBY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="chce_dobrowolnie", etykieta="Chcę prowadzić księgi dobrowolnie"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien,
        menu=Menu("Księgi", 30),
    ),
)
