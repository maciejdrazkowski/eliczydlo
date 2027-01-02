"""Reguły wyborów do zeznania: rozliczenie zależne od formy, prawo do rozliczenia i rachunek zwrotu."""

from __future__ import annotations

import re

from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie
from eliczydlo.moduly.pit.dane_zeznanie_wybory import RachunekZwrotu, WyboryZeznania
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = (
    "pit.zeznanie_nie_dotyczy",
    "pit.zeznanie_brak_rozliczenia",
    "pit.zeznanie_zbedne_rozliczenie",
    "pit.zeznanie_brak_prawa",
    "pit.rachunek_firmowy",
    "pit.rachunek_bledny",
)

_WZOR_IBAN = re.compile(r"[A-Z]{2}[0-9]{2}[0-9A-Z]{10,30}")


def sprawdz_wybory(wybory: WyboryZeznania, opodatkowanie: Opodatkowanie) -> None:
    # Rozliczenie z małżonkiem albo samotnym rodzicem istnieje tylko przy skali, więc forma wyznacza, czy pole jest wymagane.
    match opodatkowanie:
        case Opodatkowanie.SKALA:
            if wybory.rozliczenie is None:
                raise Odmowa(
                    kod="pit.zeznanie_brak_rozliczenia",
                    komunikat="Wybierz, czy rozliczasz się sam, z małżonkiem, czy jako samotny rodzic.",
                    co_dalej="Zaznacz sposób rozliczenia.",
                    pole="rozliczenie",
                )
        case Opodatkowanie.LINIOWY:
            if wybory.rozliczenie is not None:
                raise Odmowa(
                    kod="pit.zeznanie_zbedne_rozliczenie",
                    komunikat="Przy podatku liniowym nie ma wspólnego rozliczenia.",
                    co_dalej="Wyczyść sposób rozliczenia.",
                    pole="rozliczenie",
                )
        case _:
            # Inne formy nie mają wyborów do zeznania, więc program nie zgaduje, jaką odpowiedź zapisać.
            raise Odmowa(
                kod="pit.zeznanie_nie_dotyczy",
                komunikat="Wybory do zeznania dotyczą skali albo podatku liniowego.",
                co_dalej="Sprawdź formę opodatkowania albo wybierz wspólnika.",
            )
    if wybory.rozliczenie not in (None, Rozliczenie.SAMODZIELNIE) and wybory.prawo is None:
        raise Odmowa(
            kod="pit.zeznanie_brak_prawa",
            komunikat="Brakuje odpowiedzi, od których zależy prawo do tego rozliczenia.",
            co_dalej="Odpowiedz na pytania o małżeństwo i dzieci.",
            pole="prawo",
        )
    if wybory.rachunek is not None:
        _sprawdz_rachunek(wybory.rachunek)


def _sprawdz_rachunek(rachunek: RachunekZwrotu) -> None:
    # Rachunek zagraniczny bez kraju i SWIFT nie da się zlecić przelewu, więc jest błędem jak zły numer.
    zagraniczny = not rachunek.iban.startswith("PL")
    if not _iban_poprawny(rachunek.iban) or (zagraniczny and (rachunek.kraj is None or rachunek.swift is None)):
        raise Odmowa(
            kod="pit.rachunek_bledny",
            komunikat="Numer rachunku ma błąd.",
            co_dalej="Przepisz numer z banku.",
            pole="rachunek",
        )
    if not rachunek.prywatny:
        raise Odmowa(
            kod="pit.rachunek_firmowy",
            komunikat="Zwrot podatku nie może trafić na rachunek firmowy.",
            co_dalej="Podaj rachunek prywatny.",
            pole="rachunek",
        )


def _iban_poprawny(iban: str) -> bool:
    if _WZOR_IBAN.fullmatch(iban) is None:
        return False
    # Cztery pierwsze znaki idą na koniec, a litery zamieniają się na liczby od 10 do 35.
    przestawiony = iban[4:] + iban[:4]
    cyfry = "".join(str(int(znak, 36)) for znak in przestawiony)
    return int(cyfry) % 97 == 1
