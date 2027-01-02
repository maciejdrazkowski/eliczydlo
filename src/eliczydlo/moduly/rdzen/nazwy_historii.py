"""Nazwy operacji, encji i pól po polsku dla historii zdarzeń.

Nazwy leżą w plikach danych, a nie w rejestrze operacji, bo rejestr importuje moduły,
a usługa historii nie może ich importować. Pliki wpisuje `src/scripts/spis_nazw_historii.py`;
wiersze `nowa` encji dopisuje krok, który tworzy tabelę.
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
PLIK_ENCJI = Path(__file__).with_name("nazwy_encji.tsv")
PLIK_POL = Path(__file__).with_name("nazwy_pol.tsv")
NAGLOWEK_ENCJI = ("klucz", "nazwa", "pochodzenie")
NAGLOWEK_POL = ("operacja", "pole", "nazwa", "pochodzenie")
POCHODZENIA_NAZW = ("stara", "nowa")
# Kwota w groszach nosi końcówkę `_gr`, a formularz nazywa ją bez niej, więc pole szuka nazwy bez końcówki.
KONCOWKA_GROSZY = "_gr"
# Wejście, z którego poszło polecenie. Wielkie litery to wejścia programu, małe to stare źródła z kolumny „Źródło”.
NAZWY_WEJSCIA: dict[str, str] = {
    "CLI": "wiersz poleceń",
    "STRONA": "strona",
    "ZDALNE": "komputer zdalny",
    "WORKER": "zadanie w tle",
    "cli": "wiersz poleceń",
    "gui": "okno",
    "web": "strona",
    "worker": "zadanie w tle",
    "test": "test",
    "auto": "automatycznie",
}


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


@dataclass(frozen=True, slots=True)
class WierszEncji:
    klucz: str
    nazwa: str
    pochodzenie: str


@dataclass(frozen=True, slots=True)
class WierszPola:
    operacja: str
    pole: str
    nazwa: str
    pochodzenie: str


def _wiersze_tsv(plik: Path, naglowek: tuple[str, ...]) -> list[tuple[str, ...]]:
    """Pola wierszy po nagłówku. Zły nagłówek albo zła liczba pól to błąd pliku, bo wiersz przesunąłby nazwy."""
    with plik.open(encoding="utf-8", newline="") as f:
        linie = f.read().splitlines()
    if not linie or tuple(linie[0].split("\t")) != naglowek:
        raise ValueError(f"{plik}: brak nagłówka kolumn {', '.join(naglowek)}")
    wiersze: list[tuple[str, ...]] = []
    for numer, linia in enumerate(linie[1:], start=2):
        pola = tuple(linia.split("\t"))
        if len(pola) != len(naglowek):
            raise ValueError(f"{plik}:{numer}: wiersz ma {len(pola)} pól, a powinien mieć {len(naglowek)}")
        wiersze.append(pola)
    return wiersze


def wczytaj_encje(plik: Path) -> tuple[WierszEncji, ...]:
    """Wiersze encji po nagłówku. Powtórzony klucz, pusta nazwa i obce pochodzenie to błąd pliku."""
    wiersze: list[WierszEncji] = []
    widziane: set[str] = set()
    for numer, (klucz, nazwa, pochodzenie) in enumerate(_wiersze_tsv(plik, NAGLOWEK_ENCJI), start=2):
        if pochodzenie not in POCHODZENIA_NAZW:
            raise ValueError(f"{plik}:{numer}: nieznane pochodzenie {pochodzenie}")
        if klucz in widziane:
            raise ValueError(f"{plik}:{numer}: powtórzony klucz {klucz}")
        if not nazwa:
            raise ValueError(f"{plik}:{numer}: pusta nazwa dla {klucz}")
        widziane.add(klucz)
        wiersze.append(WierszEncji(klucz, nazwa, pochodzenie))
    return tuple(wiersze)


def wczytaj_pola(plik: Path) -> tuple[WierszPola, ...]:
    """Wiersze pól po nagłówku. Powtórzona para operacja i pole oraz pusta nazwa to błąd pliku."""
    wiersze: list[WierszPola] = []
    widziane: set[tuple[str, str]] = set()
    for numer, (operacja, pole, nazwa, pochodzenie) in enumerate(_wiersze_tsv(plik, NAGLOWEK_POL), start=2):
        if pochodzenie not in POCHODZENIA_NAZW:
            raise ValueError(f"{plik}:{numer}: nieznane pochodzenie {pochodzenie}")
        if (operacja, pole) in widziane:
            raise ValueError(f"{plik}:{numer}: powtórzone pole {pole} operacji {operacja}")
        if not nazwa:
            raise ValueError(f"{plik}:{numer}: pusta nazwa dla pola {pole}")
        widziane.add((operacja, pole))
        wiersze.append(WierszPola(operacja, pole, nazwa, pochodzenie))
    return tuple(wiersze)


@cache
def _encje() -> dict[str, str]:
    return {wiersz.klucz: wiersz.nazwa for wiersz in wczytaj_encje(PLIK_ENCJI)}


@cache
def _pola() -> dict[tuple[str, str], str]:
    return {(wiersz.operacja, wiersz.pole): wiersz.nazwa for wiersz in wczytaj_pola(PLIK_POL)}


def nazwa_encji(klucz: str) -> str:
    """Encja z dziennika po polsku; nieznany klucz zostaje bez zmian."""
    return _encje().get(klucz, klucz)


def encje_do_wyboru() -> tuple[tuple[str, str], ...]:
    """Klucz i nazwa każdej encji z pliku, alfabetycznie po nazwie."""
    return tuple(sorted(_encje().items(), key=lambda para: _klucz_sortowania(para[1])))


def nazwa_pola(operacja: str, pole: str) -> str:
    """Pole po polsku. Szuka od konkretnej operacji do samego klucza; nieznane pole zostaje bez zmian, więc nic nie znika."""
    tabela = _pola()
    bez_groszy = pole.removesuffix(KONCOWKA_GROSZY)
    for klucz in ((operacja, pole), (operacja, bez_groszy), ("*", pole), ("*", bez_groszy)):
        if klucz in tabela:
            return tabela[klucz]
    return pole


def nazwa_wejscia(klucz: str) -> str:
    """Wejście po polsku; nieznany klucz zostaje bez zmian."""
    return NAZWY_WEJSCIA.get(klucz, klucz)
