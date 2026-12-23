"""Kontrola kroków zrzutów strony: nawigacja, status HTTP, ścieżka, czekanie na HTMX i pola formularza.

Skrypt `zrzuty_strony.py` uruchamia przeglądarkę przy imporcie, więc tej logiki nie da się zaimportować w pytest.
Decyzje (odmowa, błąd, zgoda) żyją tutaj, bez efektów ubocznych, a skrypt tylko podaje im wyniki z przeglądarki.
Skrypty okna (`zrzuty_gui.py`, `zrzuty_gui_spolka.py`) czekają tu na skutek kroku: moduł nie importuje Qt, a pętlę
zdarzeń dostaje od skryptu jako wywołanie.
Każda odmowa to `RuntimeError` z opisem, co się nie zgadza: skrypt kończy się wtedy kodem różnym od zera, zamiast
zapisać zrzut błędnej strony i napisać „Zapisano”.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any


def blad_nawigacji(adres: str, blad: str | None) -> None:
    """Wynik `Page.navigate` z `errorText` to odmowa przed czekaniem na załadowanie: zdarzenie nie przyjdzie."""
    if blad:
        raise RuntimeError(f"Nawigacja do {adres} nie powiodła się: {blad}")


def sprawdz_status(opis: str, status: Any) -> None:
    """Status odpowiedzi dokumentu musi być 200. Każdy błąd albo brak odczytu to odmowa, nie pusty kadr."""
    if status != 200:
        raise RuntimeError(f"{opis}: status odpowiedzi {status!r}, oczekiwano 200")


def sprawdz_odpowiedz(sciezka_oczekiwana: str, status: Any, sciezka_faktyczna: str) -> None:
    """Po załadowaniu strony: status 200 i ta sama ścieżka co w adresie. Przekierowanie na logowanie
    (wygasła sesja) albo 500 nie mogą dać zrzutu, który wygląda jak poprawny kadr."""
    sprawdz_status(f"Strona {sciezka_oczekiwana}", status)
    if sciezka_faktyczna != sciezka_oczekiwana:
        raise RuntimeError(
            f"Strona {sciezka_oczekiwana} przekierowała na {sciezka_faktyczna}: sesja wygasła albo trasy nie ma"
        )


#: Ile co najwyżej czeka skrypt okna na skutek kroku. Wynik usługi wraca z wątku bazy i zwykle przychodzi w ułamku
#: sekundy, więc brak skutku po tym limicie to błąd biegu, a nie pusty kadr.
LIMIT_SKUTKU_S = 10.0


def czekaj_ustalona(
    gotowa: Callable[[], bool],
    czas: Callable[[], float],
    uspij: Callable[[float], None],
    limit_s: float,
    *,
    opis: str,
) -> None:
    """Czeka, aż `gotowa()` da prawdę. Po `limit_s` sekundach to błąd z `opis`, a nie ciche przejście dalej."""
    koniec = czas() + limit_s
    while not gotowa():
        if czas() >= koniec:
            raise RuntimeError(f"{opis} w {limit_s:g} s")
        uspij(0.2)


def _brak_odmowy() -> str:
    return ""


def czekaj_na_ekran(
    ekran: str,
    opis: str,
    gotowa: Callable[[], bool],
    przetworz_zdarzenia: Callable[[], object],
    *,
    odmowa: Callable[[], str] = _brak_odmowy,
    limit_s: float = LIMIT_SKUTKU_S,
    czas: Callable[[], float] = time.monotonic,
    uspij: Callable[[float], None] = time.sleep,
) -> None:
    """Czeka na skutek kroku na ekranie `ekran`. Wynik wraca sygnałem z wątku bazy, więc przed każdym sprawdzeniem
    `przetworz_zdarzenia` obraca pętlę zdarzeń Qt. Tekst z `odmowa()` (odmowa programu zgłoszona po kroku) przerywa
    czekanie od razu, bez czekania na limit: skutek już nie przyjdzie. Błąd niesie nazwę ekranu, krok i treść
    odmowy, żeby było widać, który kadr został pominięty i dlaczego."""

    def sprawdz() -> bool:
        przetworz_zdarzenia()
        powod = odmowa()
        if powod:
            raise RuntimeError(f"Ekran {ekran}: {opis}. Program odmówił: {powod}")
        return gotowa()

    czekaj_ustalona(sprawdz, czas, uspij, limit_s, opis=f"Ekran {ekran}: {opis}")


def pola_formularza_obecne(znalezione: dict[str, bool]) -> None:
    """Wynik JS z flagami „pole jest na stronie”. Brak pola to błąd: zrzut formularza bez wymaganego pola
    pokazałby inny stan niż opisany w dokumentacji."""
    brak = sorted(nazwa for nazwa, jest in znalezione.items() if not jest)
    if brak:
        raise RuntimeError(f"Na stronie brak pól formularza: {', '.join(brak)}")
