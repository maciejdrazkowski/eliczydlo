"""Chwila zapisu w bazie: UTC z milisekundami i końcówką `Z`.

Każdy zapis, który wpisuje `utworzono`, `zatwierdzono` albo `zastosowano`, woła tę funkcję.
Jeden format pozwala porównywać chwile jako tekst.
"""

from __future__ import annotations

from datetime import UTC, datetime


def chwila_utc(teraz: datetime) -> str:
    """Zwraca chwilę jako `RRRR-MM-DDTHH:MM:SS.sssZ`. Chwila bez strefy to błąd programu."""
    # Bez strefy nie wiadomo, która to chwila, więc nie zgadujemy strefy hosta.
    if teraz.utcoffset() is None:
        raise ValueError("Chwila zapisu musi mieć strefę.")
    return teraz.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
