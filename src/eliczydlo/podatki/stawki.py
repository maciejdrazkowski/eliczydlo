"""Rozwiązywanie modułu stawek podatkowych dla danego roku (
: "Wiele lat podatkowych").

Stawki są dziś zakodowane per rok w plikach `podatki/stawki_{rok}.py`
(obecnie istnieje wyłącznie `stawki_2026.py`). `podatki.obliczenia`,
`podatki.deklaracja`, `podatki.pit36_roczny`, `podatki.pit36l_roczny`,
`podatki.danina_solidarnosciowa`, `podatki.skladka_roczna` i `uslugi.podatki` NIE
importują `stawki_2026` wprost — rozstrzygają moduł stawek WYŁĄCZNIE przez
`pobierz_modul_stawek(rok)` niżej i przekazują jego stałe jawnie w dół
łańcucha wyliczeń (naprawiony defekt: silnik liczył stawkami 2026
niezależnie od roku, którego dotyczyło wyliczenie). Selektor roku
podatkowego w Ustawieniach GUI pozwala wybrać dowolny rok, a
1 stycznia 2027 wybór roku 2027 bez modułu `stawki_2027` nie może
wywrócić ekranu wyjątkiem technicznym — `BrakStawekDlaRokuError` jest
wyjątkiem DOMENOWYM z komunikatem pod odbiorcę w oknie (,
przegląd komunikatów wyjątków), który GUI łapie i pokazuje jako
informację, nie awarię.

Ten moduł tylko ROZWIĄZUJE nazwę modułu na obiekt modułu (import
dynamiczny) — nie interpretuje ani nie kopiuje żadnej stawki, więc nie
jest kolejnym miejscem, w którym trzeba pamiętać o aktualizacji co roku."""

from __future__ import annotations

import importlib
from types import ModuleType


class BrakStawekDlaRokuError(RuntimeError):
    """Brak modułu `podatki.stawki_{rok}` dla żądanego roku — stawki na
    ten rok nie zostały jeszcze zakodowane. Nie jest to błąd danych
    użytkownika ani awaria: ekrany zależne od stawek (Podatki, VAT i JPK)
    pozostają niedostępne dla tego roku, dopóki ktoś nie doda pliku
    `podatki/stawki_{rok}.py` — zgodnie z tym, jak dziś dodawano
    `stawki_2026.py`."""


def pobierz_modul_stawek(rok: int) -> ModuleType:
    """Zwraca moduł `eliczydlo.podatki.stawki_{rok}` dla danego roku.

    Podnosi `BrakStawekDlaRokuError` (komunikat pod odbiorcę w oknie),
    jeśli taki moduł jeszcze nie istnieje — wywołujący (CLI albo GUI)
    decyduje, jak to pokazać (GUI: komunikat zamiast wyjątku na ekranie).
    """
    nazwa_modulu = f"eliczydlo.podatki.stawki_{rok}"
    try:
        return importlib.import_module(nazwa_modulu)
    except ModuleNotFoundError as e:
        if e.name != nazwa_modulu:
            # ModuleNotFoundError może pochodzić z importu WEWNĄTRZ
            # istniejącego modułu stawek (inna przyczyna) — nie mylić
            # tego z brakiem samego modułu stawek.
            raise
        raise BrakStawekDlaRokuError(
            f"Brak zakodowanych stawek podatkowych dla roku {rok} "
            f"(moduł {nazwa_modulu} nie istnieje). Ekrany zależne od "
            "stawek (Podatki, VAT i JPK) są dla tego roku niedostępne, "
            "dopóki ktoś nie doda pliku podatki/stawki_"
            f"{rok}.py z aktualnymi na ten rok kwotami przepisowymi."
        ) from e


def czy_dostepne(rok: int) -> bool:
    """Predykat bez wyjątku — Ustawienia GUI używają tego do
    pokazania statusu przy selektorze roku bez łapania wyjątku na
    ścieżce, którą i tak trzeba by od razu zignorować."""
    try:
        pobierz_modul_stawek(rok)
    except BrakStawekDlaRokuError:
        return False
    return True
