"""Nazwy operacji po polsku dla historii zdarzeń.

Nazwy leżą w pliku `nazwy_operacji.tsv`, a nie w rejestrze operacji, bo rejestr importuje moduły,
a usługa historii nie może ich importować. Plik wpisuje `src/scripts/spis_nazw_historii.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from unicodedata import combining, normalize

PLIK_NAZW = Path(__file__).with_name("nazwy_operacji.tsv")
NAGLOWEK = ("klucz", "nazwa", "pochodzenie", "nieudana", "zdanie_nieudanej")
POCHODZENIA = ("stara", "nowa", "wewnetrzna")
# Sufiksy nazw, które oznaczają krok nieudany: próba, odrzucenie, odmowa wpisu w KPiR i zapis niedokończony.
SUFIKSY_NIEUDANYCH = (".nieudana", ".odrzucona", ".odmowa_kpir", ".nie_dokonczono")
SUFIKS_PROBY = ".nieudana"


@dataclass(frozen=True, slots=True)
class WierszNazwy:
    klucz: str
    nazwa: str
    pochodzenie: str
    nieudana: str
    zdanie_nieudanej: str


@dataclass(frozen=True, slots=True)
class OpisOperacji:
    klucz: str
    nazwa: str
    nieudana: str


def wczytaj(plik: Path) -> tuple[WierszNazwy, ...]:
    """Wiersze pliku po nagłówku. Zły wiersz i powtórzony klucz to błąd pliku, bo pusta nazwa zniknęłaby po cichu."""
    with plik.open(encoding="utf-8", newline="") as f:
        linie = f.read().splitlines()
    if not linie or tuple(linie[0].split("\t")) != NAGLOWEK:
        raise ValueError(f"{plik}: brak nagłówka kolumn {', '.join(NAGLOWEK)}")
    wiersze: list[WierszNazwy] = []
    widziane: set[str] = set()
    for numer, linia in enumerate(linie[1:], start=2):
        pola = linia.split("\t")
        if len(pola) != len(NAGLOWEK):
            raise ValueError(f"{plik}:{numer}: wiersz ma {len(pola)} pól, a powinien mieć {len(NAGLOWEK)}")
        klucz, nazwa, pochodzenie, nieudana, zdanie = pola
        if pochodzenie not in POCHODZENIA:
            raise ValueError(f"{plik}:{numer}: nieznane pochodzenie {pochodzenie}")
        if klucz in widziane:
            raise ValueError(f"{plik}:{numer}: powtórzony klucz {klucz}")
        widziane.add(klucz)
        wiersze.append(WierszNazwy(klucz, nazwa, pochodzenie, nieudana, zdanie))
    return tuple(wiersze)


@cache
def _tabela() -> dict[str, WierszNazwy]:
    return {wiersz.klucz: wiersz for wiersz in wczytaj(PLIK_NAZW)}


def opis_operacji(klucz: str) -> OpisOperacji:
    """Operacja z dziennika po polsku. Nieznany klucz zostaje bez zmian, a nieudaność bierze się z sufiksu."""
    tabela = _tabela()
    wiersz = tabela.get(klucz)
    if wiersz is not None:
        return OpisOperacji(klucz, wiersz.nazwa, wiersz.nieudana)
    if klucz.endswith(SUFIKS_PROBY):
        podstawa = tabela.get(klucz.removesuffix(SUFIKS_PROBY))
        if podstawa is not None:
            nazwa = podstawa.zdanie_nieudanej or f"Nieudana próba: {podstawa.nazwa}"
            return OpisOperacji(klucz, nazwa, "tak")
    nieudana = "tak" if klucz.endswith(SUFIKSY_NIEUDANYCH) else "nie"
    return OpisOperacji(klucz, klucz, nieudana)


def operacje_do_wyboru() -> tuple[tuple[str, str], ...]:
    """Klucz i nazwa każdej operacji z pliku, alfabetycznie po nazwie."""
    wiersze = sorted(_tabela().values(), key=lambda wiersz: _klucz_sortowania(wiersz.nazwa))
    return tuple((wiersz.klucz, wiersz.nazwa) for wiersz in wiersze)


def _klucz_sortowania(nazwa: str) -> str:
    """Porządek polski w przybliżeniu: bez ogonków, „ł” jako „l”, bez wielkości liter."""
    bez_litery = nazwa.replace("ł", "l").replace("Ł", "L")
    return "".join(znak for znak in normalize("NFKD", bez_litery) if not combining(znak)).casefold()
