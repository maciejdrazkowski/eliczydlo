"""Wgrywanie plików przez stronę z limitem rozmiaru po stronie aplikacji.

Dwie warstwy: (1) `limity.LimitTresci` przerywa żądanie z 413, gdy treść
przekracza limit trasy (domyślnie 1 MiB, plik wgrywany ma limit z
`Ekran.limity_wgrywania`) — jeszcze zanim straż CSRF rozbierze formularz;
(2) `wczytaj_plik` czyta plik porcjami i też odmawia po przekroczeniu
limitu, więc trasa nie zależy od middleware. Caddy ma własne limity
per trasa (`deploy/caddy/eliczydlo.caddy`), ale limit aplikacji jest tym,
który testujemy.

Wgrany plik to wyłącznie bajty i bezpieczna nazwa (sam napis bez
katalogów); gdzie i pod jaką nazwą trafi na dysk, rozstrzyga adapter
(`klienci.polecenia.*`), nie strona.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import PurePosixPath

from fastapi import HTTPException, UploadFile

_PORCJA = 64 * 1024
_STEROWANIE = re.compile(r"[\x00-\x1f\x7f]")


def bezpieczna_nazwa(nazwa: str | None) -> str:
    """Sama nazwa pliku: bez katalogów, bez znaków sterujących, do 120
    znaków. Pusta po oczyszczeniu to 400."""
    surowa = _STEROWANIE.sub("", (nazwa or "").replace("\\", "/"))
    wynik = PurePosixPath(surowa).name.strip()
    if not wynik or wynik in {".", ".."}:
        raise HTTPException(status_code=400, detail="Plik bez nazwy.")
    return wynik[-120:]


async def wczytaj_plik(
    plik: UploadFile, *, limit: int, rozszerzenia: Collection[str]
) -> tuple[str, bytes]:
    """`(nazwa, bajty)` wgranego pliku albo HTTPException: 413 ponad
    `limit` bajtów, 415 dla rozszerzenia spoza `rozszerzenia` (małe
    litery, z kropką, np. `{".mt940", ".sta"}`), 400 dla pustego pliku."""
    nazwa = bezpieczna_nazwa(plik.filename)
    rozszerzenie = PurePosixPath(nazwa).suffix.lower()
    if rozszerzenie not in rozszerzenia:
        raise HTTPException(status_code=415, detail=f"Rozszerzenie {rozszerzenie!r} nie jest dozwolone.")
    porcje: list[bytes] = []
    rozmiar = 0
    while porcja := await plik.read(_PORCJA):
        rozmiar += len(porcja)
        if rozmiar > limit:
            raise HTTPException(status_code=413, detail=f"Plik większy niż {limit} bajtów.")
        porcje.append(porcja)
    if rozmiar == 0:
        raise HTTPException(status_code=400, detail="Plik jest pusty.")
    return nazwa, b"".join(porcje)
