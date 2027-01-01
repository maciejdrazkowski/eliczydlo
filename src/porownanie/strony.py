"""Wspólne części obu stron porównania: adapter modułu, dane firmy, konfiguracja i nazwy plików.

Stronę starą prowadzi `porownanie.stare`, nową `porownanie.strona_nowa`. Ten moduł nie importuje
`porownanie.stare`, więc strona nowa go nie ładuje nawet pośrednio. Do kodu modułu prowadzi wyłącznie
adapter `porownanie/adaptery/<modul>_<strona>.py`, który pisze moduł według kontraktu.
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

from porownanie import zdarzenia
from porownanie.model import Obserwacja, Odpowiedz, Pytanie, Srodowisko, Zdarzenie

FIRMY = Path(__file__).resolve().parent / "firmy"
PLIK_KONFIGURACJI = "config.toml"
PLIK_KOPII = "kopia-stara.sqlite"
PLIK_ODPOWIEDZI_STAREGO = "stary.json"
PLIK_ODPOWIEDZI_NOWEGO = "nowy.json"


class BladPrzygotowania(Exception):
    """Błąd przed biegiem: zły stan katalogu albo brak potrzebnego adaptera. Kończy się kodem 2."""


@dataclass(frozen=True, slots=True)
class Adapter:
    """Dwie funkcje adaptera modułu po jednej stronie, tak jak `Stary` w `porownanie.stare`."""

    wykonaj: Callable[[Srodowisko, Zdarzenie], None]
    odpowiedz: Callable[[Srodowisko, Pytanie], tuple[Obserwacja, ...]]


def adapter(modul: str, strona: str) -> Adapter:
    """Adapter `modul` po stronie `stary` albo `nowy`. Brak pliku to błąd przygotowania, bez niego nie ma wyniku."""
    nazwa = f"porownanie.adaptery.{modul}_{strona}"
    try:
        wczytany = importlib.import_module(nazwa)
    except ModuleNotFoundError as blad:
        if blad.name != nazwa:
            raise
        raise BladPrzygotowania(f"brak adaptera {modul}_{strona}") from blad
    return Adapter(
        wykonaj=cast(Callable[[Srodowisko, Zdarzenie], None], wczytany.wykonaj),
        odpowiedz=cast(Callable[[Srodowisko, Pytanie], tuple[Obserwacja, ...]], wczytany.odpowiedz),
    )


def wczytaj_firme(firma: str) -> tuple[zdarzenia.DaneFirmy, date]:
    """Dane firmy i dzień przełączenia. Firma bez starego programu albo bez dnia przełączenia to błąd przygotowania."""
    dane = zdarzenia.wczytaj(FIRMY, firma)
    if not dane.stary_program:
        raise BladPrzygotowania(f"firma {firma} nie jest w starym programie")
    if dane.dzien_przelaczenia is None:
        raise BladPrzygotowania(f"firma {firma} nie ma dnia przełączenia")
    return dane, dane.dzien_przelaczenia


def konfiguracja(katalog: Path) -> Path:
    plik = katalog / PLIK_KONFIGURACJI
    if not plik.is_file():
        raise BladPrzygotowania(f"brak {PLIK_KONFIGURACJI} w katalogu {katalog}")
    return plik


def odpowiedz_firmy(firma: str, pytanie: Pytanie, obserwacje: tuple[Obserwacja, ...]) -> Odpowiedz:
    # Numer trzycyfrowy, bo zgodność z kontraktem id `firma:<id>/<modul>/<nr trzycyfrowo>`.
    return Odpowiedz(
        przypadek=f"firma:{firma}/{pytanie.modul}/{pytanie.nr:03d}",
        pola=pytanie.pola,
        obserwacje=obserwacje,
    )

