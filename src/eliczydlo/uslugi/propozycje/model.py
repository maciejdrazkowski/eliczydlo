"""Pozycja paczki miesiąca: klucz, grupa, kod planu i skutek.

Pozycja nie zapisuje niczego. Skutek liczy usługa księgowania w próbie, która się wycofuje, a kod planu mówi, czy
podgląd i zatwierdzenie widzą ten sam stan.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from eliczydlo.bledy import BladProgramuError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.plan_zmiany import kod_planu

Grupa = Literal["pytanie", "do_sprawdzenia", "zablokowana", "z_reguly"]

#: Kolejność grup na liście i ich nazwy dla człowieka (okno, strona, CLI).
KOLEJNOSC_GRUP: tuple[Grupa, ...] = ("pytanie", "do_sprawdzenia", "zablokowana", "z_reguly")
NAZWY_GRUP: dict[Grupa, str] = {
    "pytanie": "Pytania",
    "do_sprawdzenia": "Do sprawdzenia",
    "zablokowana": "Zablokowane",
    "z_reguly": "Z reguły",
}

#: Najdalej w przód, o ile zakup z zamkniętego miesiąca przechodzi do pierwszego otwartego.
MAKS_PRZESUNIEC_MIESIECY = 24

_OKRES = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class Skutek:
    """Co zapis zmienia: koszt w KPiR, VAT odliczony w rejestrze i zapłata; `zdania` opisują to po polsku."""

    koszt: Decimal | None
    vat_odliczony: Decimal | None
    zaplata: Decimal | None
    zdania: tuple[str, ...]


@dataclass(frozen=True)
class Wariant:
    """Jedna droga z pozycji: zapis z podanymi argumentami albo otwarcie pełnego okna (`otworz`)."""

    kod: str
    etykieta: str
    operacja: str
    argumenty: tuple[tuple[str, str], ...]
    skutek: Skutek | None
    otworz: str | None
    odmowa: str | None


@dataclass(frozen=True)
class Powod:
    """Powód, dla którego pozycja wymaga decyzji; `wymaga_tekstu` mówi, że człowiek musi coś wpisać."""

    kod: str
    etykieta: str
    wymaga_tekstu: bool


@dataclass(frozen=True)
class PozycjaPaczki:
    klucz: str
    rodzaj: str
    grupa: Grupa
    tytul: str
    podstawa: str
    operacja: str | None
    argumenty: tuple[tuple[str, str], ...]
    odcisk_danych: str
    zalezy_od: tuple[str, ...]
    skutek: Skutek | None
    pytanie: str | None
    warianty: tuple[Wariant, ...]
    powody: tuple[Powod, ...]
    uwaga: str
    regula_id: int | None
    kod: str


def sprawdz_okres(okres: str) -> None:
    if _OKRES.fullmatch(okres) is None:
        raise NieprawidloweDaneError("Podaj miesiąc jako RRRR-MM.", kod="paczka.okres")


def przesun(miesiac: str, o: int) -> str:
    """Miesiąc `o` miesięcy dalej (ujemne wstecz), w postaci RRRR-MM."""
    indeks = int(miesiac[:4]) * 12 + (int(miesiac[5:7]) - 1) + o
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def okres_pozycji(cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str) -> str:
    """Miesiąc, w którym ujmuje się pozycje z `miesiac`: on sam, gdy jest otwarty, albo pierwszy otwarty następny,
    najwyżej `MAKS_PRZESUNIEC_MIESIECY` miesięcy dalej."""
    sprawdz_okres(miesiac)
    for o in range(MAKS_PRZESUNIEC_MIESIECY + 1):
        kandydat = przesun(miesiac, o)
        if not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, kandydat):
            return kandydat
    raise NieprawidloweDaneError(
        f"Od miesiąca {miesiac} nie ma otwartego miesiąca w ciągu {MAKS_PRZESUNIEC_MIESIECY} miesięcy.",
        kod="paczka.brak_otwartego_miesiaca",
    )


def _kwota(wartosc: Decimal | None) -> str | None:
    return None if wartosc is None else format(wartosc, "f")


def _skutek_do_kodu(skutek: Skutek | None) -> dict[str, object] | None:
    if skutek is None:
        return None
    return {
        "koszt": _kwota(skutek.koszt),
        "vat_odliczony": _kwota(skutek.vat_odliczony),
        "zaplata": _kwota(skutek.zaplata),
        "zdania": list(skutek.zdania),
    }


def kod_pozycji(p: PozycjaPaczki) -> str:
    """Kod pozycji: klucz, odcisk danych faktury, grupa, operacja, argumenty i skutek. Tytuł, uwaga i podstawa do
    kodu nie wchodzą, bo to tekst dla człowieka."""
    return kod_planu(
        {
            "klucz": p.klucz,
            "odcisk_danych": p.odcisk_danych,
            "grupa": p.grupa,
            "operacja": p.operacja,
            "argumenty": [list(para) for para in p.argumenty],
            "skutek": _skutek_do_kodu(p.skutek),
        }
    )


def odcisk(wiersz: Mapping[str, object]) -> str:
    """Odcisk danych wejściowych pozycji: te same wartości zamienione na napisy, z kodu planu."""
    return kod_planu({klucz: str(wartosc) for klucz, wartosc in wiersz.items()})


def lancuch_zaleznosci(pozycja: PozycjaPaczki, paczka_wg_klucza: Mapping[str, PozycjaPaczki]) -> tuple[PozycjaPaczki, ...]:
    """Pozycje, od których `pozycja` zależy, także pośrednio, w kolejności wykonania; każda raz. Wspólne dla paczki
    i planu zmiany, żeby skutek nie zależał od pozycji niepowiązanych."""
    wynik: list[PozycjaPaczki] = []
    odwiedzone: set[str] = set()

    def idz(p: PozycjaPaczki) -> None:
        for klucz in p.zalezy_od:
            if klucz in odwiedzone:
                continue
            odwiedzone.add(klucz)
            if klucz not in paczka_wg_klucza:
                raise BladProgramuError(
                    f"Pozycja {p.klucz} zależy od {klucz}, którego nie ma w paczce.", kod="paczka.zaleznosc_brak"
                )
            zaleznosc = paczka_wg_klucza[klucz]
            idz(zaleznosc)
            wynik.append(zaleznosc)

    idz(pozycja)
    return tuple(wynik)
