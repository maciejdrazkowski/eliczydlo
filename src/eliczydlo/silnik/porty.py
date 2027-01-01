"""Porty: wejścia do świata zewnętrznego (sieć, dysk). Silnik nie zna żadnego portu sam.

Każdy port ma tu `Protocol`, pole w `Porty` i wersję w `Porty.zabronione()`, która przy użyciu
zgłasza błąd programu. Implementację składa `porty_z_configu`, atrapę daje `tests/atrapy/porty.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Never, Protocol


@dataclass(frozen=True, slots=True)
class CelKopii:
    """Cel wysyłki kopii z `[[backup.cele]]` w configu."""

    nazwa: str
    sciezka: str
    szyfrowanie_wymagane: bool


class BladKopii(OSError):
    """Błąd wysyłki kopii z powodem dla użytkownika.

    `kod` mówi, którego przypadku dotyczy (brak programu, czas, niezgodność, cel bez crypt). `komunikat`
    nie zawiera haseł ani treści configu rclone.
    """

    def __init__(self, kod: str, komunikat: str) -> None:
        super().__init__(komunikat)
        self.kod = kod


class PortKopiiZdalnej(Protocol):
    """Kopiuje katalog do celu, a potem sprawdza zgodność kopii.

    Błąd kopiowania albo sprawdzenia to `OSError` z powodem. Błąd programu zostaje `ValueError`.
    """

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        """Wysyła `lokalny` do `zdalny` w celu. `tylko` ogranicza wysyłkę do jednego pliku z katalogu."""


@dataclass(frozen=True, slots=True)
class Porty:
    kopia_zdalna: PortKopiiZdalnej

    @staticmethod
    def zabronione() -> Porty:
        return _PortyZabronione(kopia_zdalna=_KopiaZdalnaZabroniona())


class _PortyZabronione(Porty):
    __slots__ = ()

    def __getattr__(self, nazwa: str) -> Never:
        raise ValueError(f"port `{nazwa}` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _KopiaZdalnaZabroniona:
    __slots__ = ()

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        raise ValueError("port `kopia_zdalna` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")
