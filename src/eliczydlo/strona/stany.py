"""Wspólne stany strony, które wypełniają typy FH: pasek środowiska KSeF i sprawdzenie nowej wersji przy starcie.

Zajętość bazy i brak połączenia nie mają tu kodu. Tekst zajętości stoi w `rama.py`, a komunikat o braku połączenia
w `baza.html`, bo tylko tam jest widoczny po stracie łączności.
"""

from __future__ import annotations

import getpass
import tomllib
from pathlib import Path
from typing import Final

from eliczydlo.moduly.rdzen.dane_wersja import SprawdzWersje, WynikWersji
from eliczydlo.moduly.rdzen.operacje_wersja import OPERACJE_WERSJI, OperacjaWersji
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa

KLUCZ_SPRAWDZENIA: Final = "rdzen.wersja_sprawdz"
SRODOWISKO_TESTOWE: Final = "test"


def srodowisko_testowe(config: Path | None) -> bool:
    """Pasek środowiska KSeF: prawda, gdy domyślne środowisko firmy to test. Produkcja paska nie ma.

    Brak configu, sekcji albo klucza daje brak paska. Środowisko nie jest zgadywane, więc pasek nie mówi „test”
    bez wpisu w configu.
    """
    if config is None or not config.is_file():
        return False
    dane = _wczytaj(config)
    ksef = dane.get("ksef", {})
    if not isinstance(ksef, dict):
        return False
    return ksef.get("srodowisko_domyslne") == SRODOWISKO_TESTOWE


def sprawdz_przy_starcie(sr: Srodowisko, config: Path | None) -> WynikWersji | None:
    """Sprawdzenie nowej wersji przy starcie, tylko gdy `[aktualizacja] sprawdzaj_przy_starcie` ma true.

    Idzie tą samą operacją co ręczne sprawdzenie, więc wynik i ślad są takie jak z przycisku. Zwraca wynik tylko
    wtedy, gdy jest nowsza wersja. Odmowa albo brak odpowiedzi nie jest błędem strony: pasek się nie pokazuje
    i okno błędu też nie.
    """
    if config is None:
        return None
    # Nieczytelny config nie zatrzymuje startu: lista firm pokazuje jego powód, a sprawdzenie wersji po prostu nie rusza.
    # `TOMLDecodeError` i `UnicodeDecodeError` to `ValueError`, więc łapie się je razem z brakiem pliku.
    try:
        if not _sprawdzaj_przy_starcie(config):
            return None
    except (Odmowa, OSError, ValueError):
        return None
    try:
        wyk = wykonaj(
            sr,
            Zlecenie(
                config=config,
                wykonawca=Wykonawca(osoba=getpass.getuser(), wejscie=Wejscie.STRONA),
                op=_operacja_sprawdzenia(),
                dane=SprawdzWersje(),
                id_polecenia=sr.nowe_id(),
            ),
        )
    except Odmowa:
        return None
    wynik = wyk.wynik
    if wyk.stan is StanWykonania.WYKONANE and isinstance(wynik, WynikWersji) and wynik.jest_nowa:
        return wynik
    return None


def pasek_aktualizacji(wynik: WynikWersji | None) -> str:
    """Tekst paska pod górnym paskiem z numerem nowej wersji, adresem wydania i tym, co dalej."""
    if wynik is None:
        return ""
    return f"Jest nowsza wersja {wynik.najnowsza}. Strona wydania: {wynik.adres}. {wynik.co_dalej}"


def _sprawdzaj_przy_starcie(config: Path) -> bool:
    if not config.is_file():
        return False
    dane = _wczytaj(config)
    aktualizacja = dane.get("aktualizacja", {})
    wartosc = aktualizacja.get("sprawdzaj_przy_starcie", False) if isinstance(aktualizacja, dict) else False
    if not isinstance(wartosc, bool):
        # Zły typ to odmowa, a nie cicha zgoda ani cichy brak sprawdzenia: program nie zgaduje intencji
        raise Odmowa(
            kod="konfiguracja.aktualizacja_przy_starcie",
            komunikat=f"config.toml [aktualizacja] sprawdzaj_przy_starcie ma być true albo false, nie {wartosc!r}.",
            co_dalej="Wpisz true albo false bez cudzysłowu.",
        )
    return wartosc


def _operacja_sprawdzenia() -> OperacjaWersji:
    for op in OPERACJE_WERSJI:
        if op.klucz == KLUCZ_SPRAWDZENIA:
            return op
    raise ValueError(f"Brak operacji {KLUCZ_SPRAWDZENIA} w rejestrze wersji.")


def _wczytaj(config: Path) -> dict[str, object]:
    with config.open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    return dane
