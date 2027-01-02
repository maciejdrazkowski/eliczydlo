"""Cytaty kart doradcy: rozpoznanie aktu i sprawdzenie cytatu w tekście aktu z ELI.

Cytat porównuje się po samych literach i cyfrach, małymi literami. Najpierw szuka się go w brzmieniu
jednostki z `przepisy`, potem w całym tekście aktu. Trafienie tylko w całym tekście nie ma sumy
brzmienia jednostki, więc `sha256` zostaje puste i karta nie dostaje kontroli zmiany tej jednostki.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

from eliczydlo.przepisy.zbior import AKTY_PLIK
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.podstawa import Brzmienie, Przepisy

# Zapis pozycji w karcie: „Dz.U. 2026 poz. 1263”, „DU 2026 poz. 592”, „DU/2026/592” albo „MP 2026 poz. 5”.
_POZYCJA = re.compile(r"(Dz\.\s?U\.|DU|MP)(?:\s+|/)(\d{4})(?:\s+poz\.\s*|/)(\d+)(?!\d)")


@dataclass(frozen=True, slots=True)
class WynikCytatu:
    znaleziony: bool
    w_jednostce: bool
    # Suma brzmienia jednostki, albo puste, gdy cytat jest tylko w całym tekście aktu.
    sha256: str


@dataclass(frozen=True, slots=True)
class _TekstAktu:
    eli_tekstu: str
    stan_prawny: date
    plik: str


@cache
def _wykaz() -> dict[str, tuple[_TekstAktu, ...]]:
    """Akt bazowy z `akty.toml` i jego teksty, także tekst jednolity."""
    with AKTY_PLIK.open("rb") as plik:
        dane = tomllib.load(plik)
    wynik: dict[str, tuple[_TekstAktu, ...]] = {}
    for akt in dane.get("akt", []):
        teksty = tuple(
            _TekstAktu(eli_tekstu=str(t["eli_tekstu"]), stan_prawny=t["stan_prawny"], plik=str(t["plik"]))
            for t in akt.get("tekst", [])
        )
        wynik[str(akt["eli"])] = teksty
    return wynik


def _bazowy(eli: str) -> str:
    """Tekst jednolity zamienia się na akt bazowy, bo karta i `przepisy` liczą się z aktem bazowym."""
    wykaz = _wykaz()
    if eli in wykaz:
        return eli
    for baza, teksty in wykaz.items():
        if any(t.eli_tekstu == eli for t in teksty):
            return baza
    raise ValueError(f"akt {eli} nie jest w akty.toml")


def rozpoznaj_akt(napis: str, znane: tuple[tuple[str, str], ...]) -> str:
    """ELI aktu bazowego dla napisu z karty. Napis z pozycją idzie po pozycji, bez pozycji po nazwie."""
    dopasowanie = _POZYCJA.search(napis)
    if dopasowanie is not None:
        rodzaj = "MP" if dopasowanie.group(1) == "MP" else "DU"
        return _bazowy(f"{rodzaj}/{dopasowanie.group(2)}/{dopasowanie.group(3)}")
    for nazwa, eli in znane:
        if nazwa == napis:
            return eli
    raise ValueError(f"nieznany akt „{napis}”, dopisz go do karty_akty.toml")


def _norm(tekst: str) -> str:
    return "".join(znak for znak in tekst.lower() if znak.isalnum())


def _plik_tekstu(eli: str, teksty: Path, dzien: date) -> Path:
    """Plik tekstu aktu, który obowiązywał w dniu `dzien`. Brak pliku to błąd karty, nie brak cytatu."""
    wersje = [t for t in _wykaz().get(eli, ()) if t.stan_prawny <= dzien]
    if not wersje:
        raise ValueError(f"brak tekstu aktu {eli} na dzień {dzien:%d.%m.%Y}")
    wybrany = max(wersje, key=lambda t: t.stan_prawny)
    plik = teksty / wybrany.plik
    if not plik.is_file():
        raise ValueError(f"brak pliku tekstu aktu {eli}: {plik}")
    return plik


@cache
def _litery(plik: Path) -> str:
    return _norm(plik.read_text(encoding="utf-8"))


def _brzmienie(przepisy: Przepisy, p: Podstawa, dzien: date) -> Brzmienie | None:
    try:
        return przepisy.brzmienie(p, dzien)
    except Odmowa as odmowa:
        # Brak brzmienia jednostki nie jest błędem: cytat można szukać w całym akcie.
        if odmowa.kod != "przepisy.brak_brzmienia":
            raise
        return None


def sprawdz_cytat(przepisy: Przepisy, teksty: Path, p: Podstawa, dzien: date) -> WynikCytatu:
    plik = _plik_tekstu(p.eli, teksty, dzien)
    cytat = _norm(p.cytat)
    if not cytat:
        # Pusty cytat pasowałby do każdego tekstu, więc nie jest potwierdzony.
        return WynikCytatu(znaleziony=False, w_jednostce=False, sha256="")
    brzmienie = _brzmienie(przepisy, p, dzien)
    if brzmienie is not None and cytat in _norm(brzmienie.tresc):
        return WynikCytatu(znaleziony=True, w_jednostce=True, sha256=brzmienie.sha256)
    return WynikCytatu(znaleziony=cytat in _litery(plik), w_jednostce=False, sha256="")


def przyszle_brzmienia(teksty: Path, p: Podstawa, dzien: date) -> tuple[date, ...]:
    """Dni stanu prawnego późniejszych tekstów aktu, w których cytat już stoi.

    Brzmienie ogłoszone na przyszłość skrypt tylko wypisuje. Do sum karty wchodzi dopiero wpis w nakładce.
    """
    cytat = _norm(p.cytat)
    if not cytat:
        return ()
    znalezione: set[date] = set()
    for tekst in _wykaz().get(p.eli, ()):
        plik = teksty / tekst.plik
        if tekst.stan_prawny > dzien and plik.is_file() and cytat in _litery(plik):
            znalezione.add(tekst.stan_prawny)
    return tuple(sorted(znalezione))
