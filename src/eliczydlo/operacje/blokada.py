"""Blokada wykonania: plik `blokady/<id_polecenia>` obok bazy firmy.

System zwalnia blokadę, gdy proces zniknie. Następna próba z tym samym
identyfikatorem widzi wolną blokadę i wie, że poprzedni wykonawca nie skończył.
"""

from __future__ import annotations

import errno
import sys
from pathlib import Path
from typing import BinaryIO

from eliczydlo.silnik.odmowa import Odmowa

# Katalog firmy bez prawa zapisu to ta sama odmowa na każdej drodze, która zajmuje blokadę.
_BRAK_PRAWA = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


def brak_prawa_zapisu(katalog: Path) -> Odmowa:
    """Odmowa dla katalogu firmy, do którego program nie może pisać. Blokada i skutek jeszcze nic nie zapisały."""
    return Odmowa(
        kod="operacje.tylko_do_odczytu",
        komunikat=f"Brak prawa zapisu do katalogu firmy {katalog}. Nic nie zapisano.",
        co_dalej="Nadaj prawo zapisu do tego katalogu i ponów polecenie z tym samym identyfikatorem.",
    )


def zajmij(baza: Path, id_polecenia: str) -> BinaryIO | None:
    """Zajmuje blokadę wykonania. `None`, gdy inny proces ją trzyma.

    Brak prawa zapisu do katalogu firmy daje `Odmowę`. Brak miejsca i inne błędy systemu idą dalej jako `OSError`.
    """
    katalog = baza.parent / "blokady"
    try:
        katalog.mkdir(exist_ok=True)
        plik = (katalog / id_polecenia).open("a+b")
    except OSError as blad:
        if blad.errno in _BRAK_PRAWA:
            raise brak_prawa_zapisu(baza.parent) from blad
        raise
    if _zablokuj(plik):
        return plik
    plik.close()
    return None


def zwolnij(plik: BinaryIO) -> None:
    _odblokuj(plik)
    plik.close()


def _zablokuj(plik: BinaryIO) -> bool:
    if sys.platform == "win32":
        import msvcrt

        # msvcrt blokuje bajt pod bieżącą pozycją, więc zawsze bajt 0.
        plik.seek(0)
        try:
            msvcrt.locking(plik.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as blad:
            # Zajęta blokada to EACCES albo EDEADLK; inny błąd to awaria dysku, której nie wolno ukryć.
            if blad.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
        return True

    import fcntl

    try:
        fcntl.flock(plik.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _odblokuj(plik: BinaryIO) -> None:
    if sys.platform == "win32":
        import msvcrt

        plik.seek(0)
        msvcrt.locking(plik.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(plik.fileno(), fcntl.LOCK_UN)
