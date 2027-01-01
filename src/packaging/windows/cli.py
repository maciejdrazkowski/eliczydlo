"""Punkt wejścia konsolowego pliku wykonywalnego, odpowiednik
`python -m eliczydlo.wejscie_cli`. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

import sys

from eliczydlo.wejscie_cli import main, wyjscie_utf8

if __name__ == "__main__":
    wyjscie_utf8()
    sys.exit(main(sys.argv[1:]))
