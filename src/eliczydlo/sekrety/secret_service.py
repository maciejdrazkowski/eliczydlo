"""Hasła w portfelu systemowym (libsecret) przez program `secret-tool`.

Wartość hasła idzie do programu wejściem, nigdy argumentem: argumenty procesu są widoczne dla innych użytkowników systemu.
"""

from __future__ import annotations

import subprocess

from eliczydlo.silnik.odmowa import Odmowa

PROGRAM = "secret-tool"

#: Po tym czasie portfel uznajemy za zablokowany. Bez limitu czekalibyśmy na okno odblokowania, którego nikt nie zobaczy.
LIMIT_SEKUNDY = 30.0


def odczytaj(nip: str, nazwa: str) -> str:
    """Hasło `nazwa` podmiotu `nip` z portfela. Wynik to dosłownie stdout programu."""
    try:
        wynik = subprocess.run(
            [PROGRAM, "lookup", *_atrybuty(nip, nazwa)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=LIMIT_SEKUNDY,
        )
    except FileNotFoundError as blad:
        raise _brak_programu() from blad
    except subprocess.TimeoutExpired as blad:
        raise _zablokowany() from blad
    if wynik.returncode == 1 and not wynik.stderr:
        # Brak wpisu: secret-tool kończy się kodem 1 bez komunikatu. Każdy inny błąd to portfel.
        raise _brak_wpisu(nazwa)
    if wynik.returncode != 0:
        raise _zablokowany()
    if not wynik.stdout:
        raise _brak_wpisu(nazwa)
    return wynik.stdout


def zapisz(nip: str, nazwa: str, wartosc: str) -> None:
    """Zapisuje hasło w portfelu. Wartość idzie na wejście programu."""
    try:
        wynik = subprocess.run(
            [PROGRAM, "store", f"--label=eliczydlo {nip} {nazwa}", *_atrybuty(nip, nazwa)],
            input=wartosc,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=LIMIT_SEKUNDY,
        )
    except FileNotFoundError as blad:
        raise _brak_programu() from blad
    except subprocess.TimeoutExpired as blad:
        raise _zablokowany() from blad
    if wynik.returncode != 0:
        raise Odmowa(
            kod="sekrety.zapis_hasla_nieudany",
            komunikat=f"Portfel nie przyjął hasła {nazwa} podmiotu NIP {nip}.",
            co_dalej="Sprawdź, czy portfel jest odblokowany, i zapisz hasło ponownie.",
        )


def _atrybuty(nip: str, nazwa: str) -> list[str]:
    return ["service", "eliczydlo", "nip", nip, "nazwa", nazwa]


def _brak_programu() -> Odmowa:
    return Odmowa(
        kod="sekrety.brak_programu",
        komunikat=f"Nie znaleziono programu {PROGRAM}. Bez niego nie odczytasz haseł z portfela systemowego.",
        co_dalej="Zainstaluj pakiet libsecret-tools albo wybierz inne [sekrety] zrodlo.",
    )


def _zablokowany() -> Odmowa:
    return Odmowa(
        kod="sekrety.portfel_zablokowany",
        komunikat="Portfel systemowy jest zamknięty albo niedostępny, więc hasła nie da się odczytać.",
        co_dalej="Odblokuj portfel w systemie i uruchom program ponownie.",
    )


def _brak_wpisu(nazwa: str) -> Odmowa:
    return Odmowa(
        kod="sekrety.brak_wpisu",
        komunikat=f"W portfelu nie ma hasła {nazwa} dla tego podmiotu.",
        co_dalej=f"Zapisz hasło {nazwa} w portfelu.",
    )
