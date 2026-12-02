"""Kody zapasowe drugiego składnika.

Dziesięć kodów, każdy jednorazowy, pokazany właścicielowi raz (po
rejestracji TOTP); w `web.db` leży tylko skrót argon2. Utrata telefonu i
kodów to procedura przez ssh (`eliczydlo web konto-resetuj-2fa`), bez
odzyskiwania e-mailem.
"""

from __future__ import annotations

import secrets

from eliczydlo.web.auth import haslo

LICZBA_KODOW = 10
#: Bez znaków mylonych na papierze (0/O, 1/I/L).
_ALFABET = "23456789abcdefghjkmnpqrstuvwxyz"
_DLUGOSC = 10


def nowe_kody() -> list[str]:
    """Kody w postaci do pokazania: `xxxxx-xxxxx`."""
    kody = []
    for _ in range(LICZBA_KODOW):
        znaki = "".join(secrets.choice(_ALFABET) for _ in range(_DLUGOSC))
        kody.append(f"{znaki[:5]}-{znaki[5:]}")
    return kody


def postac_kanoniczna(kod: str) -> str:
    """Wpisany kod bez spacji i myślników, małymi literami."""
    return "".join(z for z in kod.lower() if z.isalnum())


def wyglada_na_kod(kod: str) -> bool:
    kanon = postac_kanoniczna(kod)
    return len(kanon) == _DLUGOSC and all(z in _ALFABET for z in kanon)


def skroty(kody: list[str]) -> list[str]:
    return [haslo.skrot(postac_kanoniczna(kod)) for kod in kody]


def pasujacy(kod: str, niezuzyte: list[tuple[int, str]]) -> int | None:
    """Id kodu, którego skrót pasuje do wpisanego, albo `None`."""
    kanon = postac_kanoniczna(kod)
    for kod_id, skrot_kodu in niezuzyte:
        if haslo.zgodne(skrot_kodu, kanon):
            return kod_id
    return None
