"""Punkt wejścia konsolowego pliku wykonywalnego, odpowiednik
`python -m eliczydlo`. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

import sys

from eliczydlo.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
