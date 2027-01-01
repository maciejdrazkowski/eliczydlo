"""Operacje modułu doradca. Karty są tylko do czytania i nie mają operacji w tym kroku."""

from __future__ import annotations

from typing import Never

from eliczydlo.operacje.deklaracja import Operacja

OPERACJE: tuple[Operacja[Never, Never, Never, Never], ...] = ()
