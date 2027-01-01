"""Blokady cofnięcia: zdarzenia, które po przełączeniu wyszły na zewnątrz albo dostały numer.

Przełączenie zapisuje, które wiersze już spełniają warunki blokad, a cofnięcie porównuje z tym stan bieżący.
Oba czytają to samo zapytanie i ten sam zapis JSON, więc nie mogą się rozjechać.
"""

from __future__ import annotations

import json
import sqlite3

from eliczydlo.przeniesienie.opis import NAZWA_TABELI_BLOKADY, BlokadaCofniecia, OpisModulu


def spelnione(
    conn: sqlite3.Connection, opisy: tuple[OpisModulu, ...]
) -> tuple[tuple[BlokadaCofniecia, tuple[int, ...]], ...]:
    """Każda blokada z opisów razem z id wierszy, które dziś spełniają jej warunek, rosnąco. Kolejność jak w opisach."""
    wynik: list[tuple[BlokadaCofniecia, tuple[int, ...]]] = []
    for opis in opisy:
        for blokada in opis.blokady_cofniecia:
            # `wczytaj` sprawdza to samo przy wczytaniu, ale `OpisModulu` można zbudować w kodzie, więc sprawdzam i tu.
            if not NAZWA_TABELI_BLOKADY.fullmatch(blokada.tabela):
                raise ValueError(f"Niedozwolona nazwa tabeli w blokadzie: {blokada.tabela!r}.")
            wiersze: list[tuple[int]] = conn.execute(
                f"SELECT id FROM {blokada.tabela} WHERE {blokada.warunek}"
            ).fetchall()
            wynik.append((blokada, tuple(sorted(wiersz[0] for wiersz in wiersze))))
    return tuple(wynik)


def zapis(conn: sqlite3.Connection, opisy: tuple[OpisModulu, ...]) -> str:
    """Tekst `blokady_json` zapisywany przy przełączeniu."""
    wpisy = [
        {"tabela": blokada.tabela, "opis": blokada.opis, "id": list(wiersze)}
        for blokada, wiersze in spelnione(conn, opisy)
    ]
    return json.dumps(wpisy, ensure_ascii=False)


def odczyt(tekst: str) -> dict[tuple[str, str], set[int]]:
    """Zapisane id wierszy po parze (tabela, opis). Kształt zapisu pilnuje ten sam moduł, który go tworzy."""
    dane: object = json.loads(tekst)
    if not isinstance(dane, list):
        raise ValueError("blokady_json nie jest listą; to błąd programu.")
    zapisane: dict[tuple[str, str], set[int]] = {}
    for wpis in dane:
        if not isinstance(wpis, dict):
            raise ValueError("blokady_json ma wpis, który nie jest obiektem; to błąd programu.")
        tabela = wpis.get("tabela")
        opis = wpis.get("opis")
        klucze = wpis.get("id")
        if not isinstance(tabela, str) or not isinstance(opis, str) or not isinstance(klucze, list):
            raise ValueError("Wpis blokady_json ma złe pola; to błąd programu.")
        zbior = zapisane.setdefault((tabela, opis), set())
        for klucz in klucze:
            if not isinstance(klucz, int) or isinstance(klucz, bool):
                raise ValueError("Klucz w blokady_json nie jest liczbą całkowitą; to błąd programu.")
            zbior.add(klucz)
    return zapisane
