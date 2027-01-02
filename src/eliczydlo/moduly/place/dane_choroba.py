"""Dane wynagrodzenia i zasiłku chorobowego: jeden miesiąc dla reguły oraz polecenie dla usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.place.dane_nieobecnosci import PrzyczynaChoroby
from eliczydlo.moduly.place.dane_podstawa_zasilku import TytulZasilku, UzupelnieniePodstawy
from eliczydlo.silnik.okres import Okres


class Chorobowe(Enum):
    # Pracownik podlega chorobowemu obowiązkowo, a zleceniobiorca dobrowolnie. Od tego zależy wyczekiwanie.
    # BRAK to zleceniobiorca bez dobrowolnego chorobowego: zasiłku nie ma, więc reguła odmawia.
    OBOWIAZKOWE = auto()
    DOBROWOLNE = auto()
    BRAK = auto()


@dataclass(frozen=True, slots=True)
class DaneChoroby:
    """Jeden miesiąc niezdolności z danymi, które reguła czyta. Okres leży w jednym miesiącu."""

    tytul: TytulZasilku
    przyczyna: PrzyczynaChoroby
    okres: Okres
    data_urodzenia: date
    poczatek_ubezpieczenia: date
    chorobowe: Chorobowe
    bez_wyczekiwania: bool
    dni_wynagrodzenia_w_roku: int
    zasilek_trwa_z_poprzedniego_roku: bool | None
    dni_okresu_zasilkowego: int
    dni_bez_prawa: int
    podstawa: Decimal
    stawka_zakladowa: Decimal | None


@dataclass(frozen=True, slots=True)
class PolecenieChoroby:
    """Polecenie z formularza dla całej niezdolności, która może obejmować kilka miesięcy."""

    umowa_id: int
    okres: Okres
    przyczyna: PrzyczynaChoroby
    bez_wyczekiwania: bool
    zasilek_trwa_z_poprzedniego_roku: bool | None
    dni_okresu_zasilkowego: int
    dni_bez_prawa: int
    stawka_zakladowa: Decimal | None
    podstawa: UzupelnieniePodstawy


@dataclass(frozen=True, slots=True)
class ZapiszDniChorobowe:
    """Oświadczenie roku: ile dni wynagrodzenia chorobowego osoba miała poza programem."""

    osoba_id: int
    rok: int
    dni: int
