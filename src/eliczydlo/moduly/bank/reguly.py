"""Wybory modułu bank. Czytniki wyciągów to usługi, a nie reguły, więc wyborów nie ma."""

from __future__ import annotations

from typing import Never

from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[Wybor[Never], ...] = ()
