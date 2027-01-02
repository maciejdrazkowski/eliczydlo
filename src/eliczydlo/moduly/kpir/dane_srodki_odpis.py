"""Dane wejściowe odpisów i klasyfikacji środków trwałych KPiR. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DaneSymbolu:
    """Symbol KŚT z polecenia: od jednej do trzech cyfr, np. „4”, „48” albo „487”."""

    symbol: str
