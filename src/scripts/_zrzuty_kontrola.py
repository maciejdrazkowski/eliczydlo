"""Kontrola kroków zrzutów strony: nawigacja, status HTTP, ścieżka, czekanie na HTMX i pola formularza.

Skrypt `zrzuty_strony.py` uruchamia przeglądarkę przy imporcie, więc tej logiki nie da się zaimportować w pytest.
Decyzje (odmowa, błąd, zgoda) żyją tutaj, bez efektów ubocznych, a skrypt tylko podaje im wyniki z przeglądarki.
Każda odmowa to `RuntimeError` z opisem, co się nie zgadza: skrypt kończy się wtedy kodem różnym od zera, zamiast
zapisać zrzut błędnej strony i napisać „Zapisano”.
"""

from __future__ import annotations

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


def czekaj_ustalona(
    gotowa: Callable[[], bool],
    czas: Callable[[], float],
    uspij: Callable[[float], None],
    limit_s: float,
) -> None:
    """Czeka, aż `gotowa()` da prawdę. Po `limit_s` sekundach to błąd, a nie ciche przejście dalej."""
    koniec = czas() + limit_s
    while not gotowa():
        if czas() >= koniec:
            raise RuntimeError(f"Strona nie skończyła wczytywania w {limit_s:g} s (HTMX nadal ładuje fragment)")
        uspij(0.2)


def pola_formularza_obecne(znalezione: dict[str, bool]) -> None:
    """Wynik JS z flagami „pole jest na stronie”. Brak pola to błąd: zrzut formularza bez wymaganego pola
    pokazałby inny stan niż opisany w dokumentacji."""
    brak = sorted(nazwa for nazwa, jest in znalezione.items() if not jest)
    if brak:
        raise RuntimeError(f"Na stronie brak pól formularza: {', '.join(brak)}")
