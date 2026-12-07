"""Zegar programu: jedno miejsce, z którego dokumenty urzędowe biorą czas.

Dwie sprawy, które wcześniej były mieszane w `datetime.now()`:

- `teraz()` daje czas świadomy strefy, w strefie czasu systemu (tej, którą
  widzi użytkownik). Z niego liczy się data dokumentu i kod urzędu.
- `czas_xsd_utc()` zapisuje moment jako `xsd:dateTime` z końcówką `Z`.
  Końcówka `Z` znaczy UTC, więc wartość jest przeliczana na UTC. Czas
  naiwny to czas systemu (tak go daje `datetime.now()`), więc przelicza się
  go tak samo jak `teraz()`. Wcześniej naiwny czas szedł do pliku z `Z`
  bez przeliczenia, czyli godzina lokalna była podpisana jako UTC.
"""

from __future__ import annotations

from datetime import datetime, timezone


def teraz() -> datetime:
    """Bieżący czas programu, świadomy strefy (strefa czasu systemu)."""
    return datetime.now().astimezone()


def czas_xsd_utc(czas: datetime) -> str:
    """Zapis `xsd:dateTime` z końcówką `Z` dla momentu przeliczonego na UTC."""
    return czas.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
