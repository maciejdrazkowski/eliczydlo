"""Wybory modułu doradca. Moduł nie ma jeszcze wyborów, bo karty są tylko do czytania."""

from __future__ import annotations

from typing import Never

from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[Wybor[Never], ...] = ()
