"""Każdy formularz POST w szablonach niesie token CSRF.

Zwykły formularz bez pola `csrf` dostaje od serwera 403, a testy tras tego nie widzą, bo same dopisują token
do żądania. Dlatego regułę sprawdza się na treści szablonów.
"""

from __future__ import annotations

import re
from pathlib import Path

import eliczydlo.web

_SZABLONY = Path(eliczydlo.web.__file__).parent / "szablony"
_FORMULARZ = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S)


def _formularze_post() -> list[tuple[str, str]]:
    return [
        (f"{plik.relative_to(_SZABLONY)}: <form{atrybuty}>", tresc)
        for plik in sorted(_SZABLONY.rglob("*.html"))
        for atrybuty, tresc in _FORMULARZ.findall(plik.read_text(encoding="utf-8"))
        if 'method="post"' in atrybuty or "hx-post" in atrybuty
    ]


def test_kazdy_formularz_post_ma_pole_csrf():
    formularze = _formularze_post()
    assert len(formularze) > 50, "wyrażenie przestało znajdować formularze"
    assert [opis for opis, tresc in formularze if 'name="csrf"' not in tresc] == []
