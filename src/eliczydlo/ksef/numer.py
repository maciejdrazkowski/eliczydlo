"""Postać numeru KSeF (`TNumerKSeF` ze schematów MF): jedno miejsce dla JPK i dla numerów wpisywanych ręcznie."""

from __future__ import annotations

import re

WZOR_NUMERU_KSEF = re.compile(
    r"([1-9]((\d[1-9])|([1-9]\d))\d{7}|M\d{9}|[A-Z]{3}\d{7})-(20[2-9][0-9]|2[1-9][0-9]{2}|[3-9][0-9]{3})"
    r"(0[1-9]|1[0-2])(0[1-9]|[1-2][0-9]|3[0-1])-([0-9A-F]{6})-?([0-9A-F]{6})-([0-9A-F]{2})"
)
