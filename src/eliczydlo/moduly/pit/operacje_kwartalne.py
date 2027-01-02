"""Operacja danych zaliczek kwartalnych: zapis sprzedaży z poprzedniego roku i odpowiedzi o wcześniejszej działalności."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_kwartalne
from eliczydlo.moduly.pit.dane_wplata import DaneKwartalnychZapisane, ZapiszDaneKwartalnych
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.wybor import Gdy


def _zdanie(w: DaneKwartalnychZapisane) -> str:
    sprzedaz = "brak" if w.sprzedaz_brutto is None else wartosc_tekst(w.sprzedaz_brutto, Jednostka.ZL)
    kurs = "brak" if w.kurs_euro is None else wartosc_tekst(w.kurs_euro, Jednostka.ZL_ZA_EUR)
    return f"Dane zaliczek kwartalnych za {w.rok} po zapisie: sprzedaż {sprzedaz}, kurs euro {kurs}."


OPERACJE_KWARTALNE: tuple[Operacja[ZapiszDaneKwartalnych, DaneKwartalnychZapisane, Never, Never], ...] = (
    Operacja(
        klucz="pit.zaliczki_dane_zapisz",
        nazwa="Dane zaliczek kwartalnych",
        opis="Zapisuje sprzedaż z VAT za poprzedni rok i odpowiedź, czy wcześniej prowadzono działalność.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDaneKwartalnych,
        wykonaj=usluga_kwartalne.zapisz_dane_kwartalnych,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok, za który wybierasz zaliczki"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            ),
            PoleWejscia(
                nazwa="wczesniejsza_dzialalnosc",
                etykieta="Czy Ty albo małżonek prowadziliście wcześniej działalność?",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="sprzedaz_brutto",
                etykieta="Sprzedaż z VAT w roku poprzednim, puste zostawia zapisaną kwotę",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wpis cofa się operacją cofnięcia wpisu z rdzenia, bez zmiany pozostałych danych roku.",
        dzien=lambda p: date(p.rok, 12, 31),
    ),
)
