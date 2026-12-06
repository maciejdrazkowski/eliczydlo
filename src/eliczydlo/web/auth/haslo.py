
"""Hasło konta: argon2id (`argon2-cffi`).

Parametry: minimum OWASP dla argon2id (19 MiB, 2 przebiegi, 1 wątek), a
nie domyślne 64 MiB biblioteki — unit strony ma `MemoryMax=256M`, a
równoległe logowania liczyłyby się w puli wątków jednocześnie. Dlatego
też semafor: naraz liczą się najwyżej dwa skróty, reszta czeka.
Parametry siedzą w samym skrócie, więc zmiana tych stałych nie unieważnia
haseł już zapisanych (`wymaga_odswiezenia`).
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError

import threading

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

#: Minimalna długość hasła konta strony (drugi składnik jest wymagany
#: zawsze, ale hasło jest pierwszą barierą przed dławieniem adresu).
MIN_DLUGOSC = 12

HASZER = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)

_NARAZ = threading.BoundedSemaphore(2)

#: Skrót atrapy do wyrównania czasu odpowiedzi dla nieznanego loginu:
#: bez niego „brak konta” odpowiada szybciej niż „złe hasło”.
_ATRAPA: str | None = None


def sprawdz_sile(haslo: str) -> None:
    if len(haslo) < MIN_DLUGOSC:
        raise NieprawidloweDaneError(f"Hasło ma mieć co najmniej {MIN_DLUGOSC} znaków.", kod="konto.haslo")
    if haslo != haslo.strip():
        raise NieprawidloweDaneError("Hasło nie może zaczynać się ani kończyć spacją.", kod="konto.haslo")


def skrot(haslo: str) -> str:
    with _NARAZ:
        return HASZER.hash(haslo)


def zgodne(skrot_hasla: str, haslo: str) -> bool:
    with _NARAZ:
        try:
            return HASZER.verify(skrot_hasla, haslo)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False


def wyrownaj_czas(haslo: str) -> None:
    """Liczy skrót atrapy, gdy loginu nie ma — ten sam koszt co złe hasło."""
    global _ATRAPA
    if _ATRAPA is None:
        _ATRAPA = skrot("atrapa-wyrownania-czasu")
    zgodne(_ATRAPA, haslo)
