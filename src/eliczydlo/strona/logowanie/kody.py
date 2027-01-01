"""Kody zapasowe drugiego składnika.

Dziesięć kodów, każdy działa raz. Pokazują się właścicielowi jeden raz, przy
rejestracji, a w `web.db` leży tylko skrót każdego z nich. Utrata telefonu
i kodów kończy się resetem drugiego składnika z wiersza poleceń, bez
odzyskiwania przez e-mail.
"""

from __future__ import annotations

import secrets

from eliczydlo.silnik.baza import konta
from eliczydlo.strona.logowanie import haslo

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


def znajdz_kod(conn: konta.Polaczenie, konto_id: int, kod: str) -> int | None:
    """Numer niezużytego kodu zapasowego pasującego do `kod` albo `None`. Sprawdza tylko odczytem:
    haszowanie jest kosztowne, więc nie może działać w bloku z blokadą zapisu. Zużycie robi
    `konta.zuzyj_kod_zapasowy` w jednym bloku z wyzerowaniem licznika, a drugi raz ten sam kod nie przejdzie."""
    if not wyglada_na_kod(kod):
        return None
    kanon = postac_kanoniczna(kod)
    for kod_id, skrot_kodu in konta.niezuzyte_kody_zapasowe(conn, konto_id):
        if haslo.zgodne(skrot_kodu, kanon):
            return kod_id
    return None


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
