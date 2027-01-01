"""Kody zapasowe drugiego składnika.

Dziesięć kodów, każdy działa raz. Pokazują się właścicielowi jeden raz, przy
rejestracji, a w `web.db` leży tylko skrót każdego z nich. Utrata telefonu
i kodów kończy się resetem drugiego składnika z wiersza poleceń, bez
odzyskiwania przez e-mail.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from eliczydlo.silnik.baza import konta
from eliczydlo.strona.logowanie import haslo

if TYPE_CHECKING:
    from datetime import datetime

LICZBA_KODOW = 10
#: Bez znaków mylonych na papierze (0/O, 1/I/L).
_ALFABET = "23456789abcdefghjkmnpqrstuvwxyz"
_DLUGOSC = 10


def nowe_kody() -> tuple[str, ...]:
    """Kody w postaci do pokazania: `xxxxx-xxxxx`."""
    kody: list[str] = []
    for _ in range(LICZBA_KODOW):
        znaki = "".join(secrets.choice(_ALFABET) for _ in range(_DLUGOSC))
        kody.append(f"{znaki[:5]}-{znaki[5:]}")
    return tuple(kody)


def postac_kanoniczna(kod: str) -> str:
    """Wpisany kod bez spacji i myślników, małymi literami."""
    return "".join(z for z in kod.lower() if z.isalnum())


def wyglada_na_kod(kod: str) -> bool:
    """Odsiewa wpis, który nie ma kształtu kodu, zanim dotknie bazy."""
    kanon = postac_kanoniczna(kod)
    return len(kanon) == _DLUGOSC and all(z in _ALFABET for z in kanon)


def skroty(kody: tuple[str, ...]) -> tuple[str, ...]:
    """Skróty do zapisu. Kody zapisuje się w postaci kanonicznej, więc wpis z myślnikiem i bez niego pasuje tak samo."""
    return tuple(haslo.skrot(postac_kanoniczna(kod)) for kod in kody)


def zuzyj_kod(conn: konta.Polaczenie, konto_id: int, kod: str, *, teraz: datetime) -> bool:
    """Zużywa kod zapasowy konta. `False`, gdy kod nie pasuje, już był zużyty
    albo zużyło go równoległe żądanie. Zużycie jest atomowe: dwa równoległe
    żądania z tym samym kodem nie przejdą oba."""
    if not wyglada_na_kod(kod):
        return False
    kanon = postac_kanoniczna(kod)
    for kod_id, skrot_kodu in konta.niezuzyte_kody_zapasowe(conn, konto_id):
        if haslo.zgodne(skrot_kodu, kanon):
            return konta.zuzyj_kod_zapasowy(conn, kod_id, teraz=teraz)
    return False


def plik_kodow(login: str, kody: tuple[str, ...]) -> str:
    """Tekst załącznika „Zapisz jako plik”. Nic nie zapisuje na serwerze:
    kody wracają z formularza i tylko się przepisują."""
    wiersze = [
        f"Kody zapasowe konta {login}",
        "Każdy kod działa raz. Przechowuj je poza komputerem, na którym logujesz się do programu.",
        "",
        *kody,
        "",
    ]
    return "\n".join(wiersze)
