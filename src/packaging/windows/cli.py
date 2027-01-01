"""Punkt wejścia konsolowego pliku wykonywalnego, odpowiednik
`python -m eliczydlo.wejscie_cli`. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

import sys

from eliczydlo.wejscie_cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
