"""Stan firmy: którym programem prowadzi się jej księgi.

Moduł zostaje na stałe i importuje tylko bibliotekę standardową, bo czytają go oba
programy. Stan rozstrzyga istnienie nowego pliku z księgami. Znacznik pilnuje tylko
tego, żeby zniknięcie nowego pliku po przełączeniu nie wyglądało jak firma jeszcze
w starym programie.
"""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum, auto
from pathlib import Path

NAZWA_NOWEJ_BAZY = "eliczydlo.ksiegi.sqlite"
NAZWA_ZNACZNIKA = "eliczydlo.ksiegi.znacznik.json"


class StanFirmy(Enum):
    BRAK = auto()
    STARA = auto()
    NOWA = auto()
    ZAGUBIONA = auto()


class StanZnacznika(Enum):
    PRZELACZONO = "przelaczono"
    COFNIETO = "cofnieto"


@dataclass(frozen=True, slots=True)
class Znacznik:
    stan: StanZnacznika
    czas: datetime | None
    id_polecenia: str | None
    stary_rozmiar: int | None
    stary_zmieniono_ns: int | None
    wal_rozmiar: int | None
    wal_zmieniono_ns: int | None


def sciezka_nowej(stara: Path) -> Path:
    return stara.parent / NAZWA_NOWEJ_BAZY


def sciezka_starej(config: Path) -> Path:
    with config.open("rb") as plik:
        dane = tomllib.load(plik)
    wpis = dane.get("sciezki", {}).get("baza_danych")
    if not isinstance(wpis, str) or not wpis:
        raise ValueError(f"W {config} brak [sciezki] baza_danych z niepustą ścieżką.")
    return config.parent / wpis


def sciezka_znacznika(stara: Path) -> Path:
    return stara.parent / NAZWA_ZNACZNIKA


def stan_firmy(stara: Path) -> StanFirmy:
    if sciezka_nowej(stara).exists():
        # Nowy plik rozstrzyga, a znacznik nigdy nie przeważa nad nim.
        return StanFirmy.NOWA
    try:
        znacznik = _czytaj_znacznik(stara)
    except ValueError:
        # Nieczytelny znacznik to ślad przełączenia, więc firmy nie wolno pokazać jako starej.
        return StanFirmy.ZAGUBIONA
    if znacznik is None:
        return StanFirmy.STARA if stara.exists() else StanFirmy.BRAK
    if znacznik.stan is StanZnacznika.COFNIETO:
        return StanFirmy.STARA if stara.exists() else StanFirmy.ZAGUBIONA
    # Przełączenie było, a nowego pliku brak: stary plik nie może wrócić po cichu.
    return StanFirmy.ZAGUBIONA


def zapisz_znacznik(stara: Path, znacznik: Znacznik) -> None:
    plik = sciezka_znacznika(stara)
    tymczasowy = plik.with_name(plik.name + ".tmp")
    # Zapis przez plik tymczasowy i zmianę nazwy: przerwanie nie zostawia ucinanego znacznika.
    with tymczasowy.open("wb") as wyjscie:
        tresc = json.dumps(_na_slownik(znacznik), ensure_ascii=False, indent=2)
        wyjscie.write(tresc.encode("utf-8"))
        wyjscie.flush()
        os.fsync(wyjscie.fileno())
    os.replace(tymczasowy, plik)


def napraw_znacznik(stara: Path) -> None:
    """Ustawia znacznik na `przelaczono`, gdy nie mówi tego sam, i zostawia go bez zapisu, gdy już mówi.

    Sprawdzenia, czy trwa przejście, tu nie ma. Wołający, który nie trzyma blokady starej bazy, musi je zrobić sam.
    """
    try:
        znacznik = _czytaj_znacznik(stara)
    except ValueError:
        znacznik = None
    if znacznik is not None and znacznik.stan is StanZnacznika.PRZELACZONO:
        # Znacznik już jest poprawny, więc przepisanie go przy każdym starcie tylko zmieniałoby plik bez powodu.
        return
    if znacznik is None:
        # Brak albo zepsuty znacznik: nowy zapisuje stan starego pliku, który program właśnie widzi.
        rozmiar, zmieniono = _rozmiar_i_zmiana(stara)
        wal_rozmiar, wal_zmieniono = _rozmiar_i_zmiana(_sciezka_wal(stara))
        znacznik = Znacznik(
            stan=StanZnacznika.PRZELACZONO,
            czas=None,
            id_polecenia=None,
            stary_rozmiar=rozmiar,
            stary_zmieniono_ns=zmieniono,
            wal_rozmiar=wal_rozmiar,
            wal_zmieniono_ns=wal_zmieniono,
        )
    zapisz_znacznik(stara, replace(znacznik, stan=StanZnacznika.PRZELACZONO))


def _czytaj_znacznik(stara: Path) -> Znacznik | None:
    """Znacznik albo `None`, gdy pliku nie ma. Zły zapis daje `ValueError`."""
    try:
        tekst = sciezka_znacznika(stara).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    dane: object = json.loads(tekst)
    if not isinstance(dane, dict):
        raise ValueError("Znacznik nie jest obiektem JSON.")
    return Znacznik(
        stan=StanZnacznika(dane.get("stan")),
        czas=_czas(dane.get("czas")),
        id_polecenia=_tekst(dane.get("id_polecenia")),
        stary_rozmiar=_liczba(dane.get("stary_rozmiar")),
        stary_zmieniono_ns=_liczba(dane.get("stary_zmieniono_ns")),
        wal_rozmiar=_liczba(dane.get("wal_rozmiar")),
        wal_zmieniono_ns=_liczba(dane.get("wal_zmieniono_ns")),
    )


def _na_slownik(znacznik: Znacznik) -> dict[str, object]:
    return {
        "stan": znacznik.stan.value,
        "czas": None if znacznik.czas is None else znacznik.czas.isoformat(),
        "id_polecenia": znacznik.id_polecenia,
        "stary_rozmiar": znacznik.stary_rozmiar,
        "stary_zmieniono_ns": znacznik.stary_zmieniono_ns,
        "wal_rozmiar": znacznik.wal_rozmiar,
        "wal_zmieniono_ns": znacznik.wal_zmieniono_ns,
    }


def _czas(wartosc: object) -> datetime | None:
    if wartosc is None:
        return None
    if not isinstance(wartosc, str):
        raise ValueError("Czas znacznika nie jest tekstem.")
    return datetime.fromisoformat(wartosc)


def _tekst(wartosc: object) -> str | None:
    if wartosc is None:
        return None
    if not isinstance(wartosc, str):
        raise ValueError("Pole znacznika nie jest tekstem.")
    return wartosc


def _liczba(wartosc: object) -> int | None:
    if wartosc is None:
        return None
    # `bool` jest podklasą `int`, ale w znaczniku nie ma logicznych pól liczbowych.
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise ValueError("Pole znacznika nie jest liczbą całkowitą.")
    return wartosc


def _sciezka_wal(stara: Path) -> Path:
    return stara.with_name(stara.name + "-wal")


def _rozmiar_i_zmiana(plik: Path) -> tuple[int | None, int | None]:
    try:
        stat = plik.stat()
    except FileNotFoundError:
        return None, None
    return stat.st_size, stat.st_mtime_ns
