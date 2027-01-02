"""Operacja zapisu dni chorobowego poza programem: formularz i zapis oświadczenia roku. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Never

from eliczydlo.moduly.place.dane_choroba import ZapiszDniChorobowe
from eliczydlo.moduly.place.usluga_choroba import zapisz_dni_chorobowe
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst


@dataclass(frozen=True, slots=True)
class FormaDniChorobowych:
    osoba_id: int
    rok: int
    dni: int


def _zapisz(k: Kontekst, f: FormaDniChorobowych) -> int:
    return zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=f.osoba_id, rok=f.rok, dni=f.dni))


def _zdanie_zapisu(_oswiadczenie_id: int) -> str:
    return "Dni chorobowego zapisano. Program odejmuje je od limitu roku."


_POLA_DNI_CHOROBOWYCH: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="osoba_id", etykieta="Numer osoby"),
    PoleWejscia(nazwa="rok", etykieta="Rok"),
    PoleWejscia(
        nazwa="dni",
        etykieta="Dni wynagrodzenia chorobowego poza programem",
        podpowiedz=(
            "Ile dni wynagrodzenia chorobowego ta osoba miała w tym roku poza programem? "
            "Policz dni u innych pracodawców i dni w tej firmie sprzed pracy w programie."
        ),
    ),
)

type OperacjaChoroby = Operacja[FormaDniChorobowych, int, Never, Never]

OPERACJE_CHOROBY: tuple[OperacjaChoroby, ...] = (
    Operacja(
        klucz="place.dni_chorobowe_zapisz",
        nazwa="Dni chorobowego w roku poza programem",
        opis="Zapisuje, ile dni wynagrodzenia chorobowego osoba miała w roku poza programem. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaDniChorobowych,
        wykonaj=_zapisz,
        pola=_POLA_DNI_CHOROBOWYCH,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis w oświadczeniach roku na liście oświadczeń.",
        ekran="/place/choroba",
    ),
)
