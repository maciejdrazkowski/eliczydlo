"""Atrapy portów dla testów: bez sieci i bez dysku poza katalogiem testu.

Atrapa kopii zdalnej zapisuje wywołania i niczego nie wysyła. Zgłasza `blad`, gdy test
chce sprawdzić drogę błędu wysyłki. Podmiana przez nazwę działa tylko dla istniejących portów.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from eliczydlo.silnik.porty import CelKopii, PortKopiiZdalnej, Porty


@dataclass(frozen=True, slots=True)
class WywolanieKopii:
    cel: CelKopii
    lokalny: Path
    zdalny: str
    limit_s: int
    tylko: str | None


@dataclass
class AtrapaKopiiZdalnej:
    wywolania: list[WywolanieKopii] = field(default_factory=list)
    blad: OSError | None = None

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        self.wywolania.append(WywolanieKopii(cel=cel, lokalny=lokalny, zdalny=zdalny, limit_s=limit_s, tylko=tylko))
        if self.blad is not None:
            raise self.blad


def atrapy_portow(*, kopia_zdalna: PortKopiiZdalnej | None = None, **podmiany: object) -> Porty:
    if podmiany:
        raise TypeError(f"Porty nie mają pola: {', '.join(sorted(podmiany))}")
    return Porty(kopia_zdalna=AtrapaKopiiZdalnej() if kopia_zdalna is None else kopia_zdalna)
