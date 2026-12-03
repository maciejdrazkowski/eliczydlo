"""Słownik kodów tytułu ubezpieczenia ZUS — rozwinięcie słowne kodu
kanonicznego z `okres_ubezpieczenia.kod_tytulu` (migracja 0026,
sześć cyfr bez spacji, np. `'051100'`).

## Świadomie MAŁY słownik

Pełny wykaz kodów tytułu ubezpieczenia liczy kilkadziesiąt pozycji
(rozporządzenie ZUS w sprawie kodów tytułu ubezpieczenia) i obejmuje m.in.
etaty, umowy zlecenia, KRUS — żadnego z nich ten program nie obsługuje i
nie ma jak wiarygodnie sprawdzić ich opisu z tego miejsca. Zakodowane są
wyłącznie dwa kody rzeczywiście używane w tym programie — `KOD_TYTULU
_UBEZPIECZENIA_DRA` w `uslugi/podatki.py` (`"05 10"`) i kod z ekranu
Profile ubezpieczeniowe (`"05 11 00"`) — plus ich najbliżsi sąsiedzi z
tej samej grupy (prowadzący działalność gospodarczą), bo te są
potwierdzone w rozporządzeniu i w istniejącym kodzie.

**Kod bez wpisu tutaj NIE jest błędem kodu** — `opis` zwraca `None`, a
warstwa usług pokazuje kod surowy zamiast zgadniętego rozwinięcia. Nigdy
odwrotnie: nie ma tu żadnego wpisu wymyślonego na zapas.

Źródło: rozporządzenie Ministra Pracy i Polityki Społecznej z 21.01.2013
r. w sprawie szczegółowych zasad i trybu postępowania w sprawach
rozliczania składek (Dz.U. 2022 poz. 2264 t.j.), załącznik — kody tytułu
ubezpieczenia grupy `05` (osoby prowadzące pozarolniczą działalność).
"""

from __future__ import annotations

#: klucz: kod KANONICZNY (sześć cyfr, bez spacji) -> opis słowny.
_OPISY: dict[str, str] = {
    "051000": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą, dla której "
        "zbieg tytułów do ubezpieczeń ogranicza obowiązek do ubezpieczenia "
        "zdrowotnego (zgłoszenie ZUS ZZA)"
    ),
    "051100": "Osoba prowadząca pozarolniczą działalność gospodarczą",
}


def opis(kod: str) -> str | None:
    """Rozwinięcie słowne kodu tytułu ubezpieczenia w postaci KANONICZNEJ
    (sześć cyfr, bez spacji) — `None`, gdy kodu nie ma w tym (celowo
    małym) słowniku. Wołający nigdy nie dostaje zgadniętego opisu."""
    return _OPISY.get(kod)


def sformatuj_do_czytania(kod_kanoniczny: str) -> str:
    """`'051100'` -> `'05 11 00'` — wyłącznie formatowanie do czytania
    (tak jak na makiecie), NIE inny kod. Baza trzyma postać kanoniczną
    (`okres_ubezpieczenia.kod_tytulu CHECK GLOB '[0-9]'x6`); ta funkcja
    nie zmienia znaczenia, tylko wstawia spacje po parze cyfr."""
    if len(kod_kanoniczny) != 6 or not kod_kanoniczny.isdigit():
        raise ValueError(
            f"Kod tytułu „{kod_kanoniczny}” nie jest postacią kanoniczną — "
            "oczekiwane dokładnie sześć cyfr bez spacji."
        )
    return f"{kod_kanoniczny[0:2]} {kod_kanoniczny[2:4]} {kod_kanoniczny[4:6]}"


def znormalizuj(kod: str) -> str:
    """Dowolny zapis (`'05 11 00'`, `'05-11-00'`, `'051100'`) -> postać
    KANONICZNA, jakiej wymaga `okres_ubezpieczenia.kod_tytulu` (CHECK w
    migracji 0026 nie przepuści spacji). Warstwa usług normalizuje TU,
    na wejściu — baza nie zgadnie, co człowiek miał na myśli.

    Podnosi `ValueError` z czytelnym komunikatem, gdy po zdjęciu spacji i
    myślników nie zostanie dokładnie sześć cyfr."""
    oczyszczony = kod.replace(" ", "").replace("-", "")
    if len(oczyszczony) != 6 or not oczyszczony.isdigit():
        raise ValueError(
            f"Kod tytułu ubezpieczenia „{kod}” nie da się sprowadzić do sześciu "
            "cyfr — sprawdź zapis (oczekiwane np. '05 11 00' albo '051100')."
        )
    return oczyszczony
