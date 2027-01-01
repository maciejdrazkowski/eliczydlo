"""Funkcja `csrf()` jest globalna w szablonach Jinja (kontrakt FG, krok 2a).

Szablony dostają ją z globalnego środowiska. Renderowanie strony nadpisuje ją tym samym tokenem z kontekstu,
więc dwie drogi dają ten sam wynik.
"""

from __future__ import annotations

from eliczydlo.strona.srodowisko import zbuduj_srodowisko


def test_csrf_jest_globalna_funkcja_szablonow() -> None:
    srodowisko = zbuduj_srodowisko(lambda: "token-sesji")

    assert srodowisko.from_string("{{ csrf() }}").render() == "token-sesji"
