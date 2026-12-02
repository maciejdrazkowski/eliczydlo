"""Aplikacja okienkowa.

Cienki klient nad tym samym rdzeniem co CLI (`eliczydlo/__main__.py`,
): `gui/**` NIE zawiera ani jednej reguły księgowej — nie
liczy VAT, nie ustala P_18A, nie parsuje/formatuje kwot, nie zna reguł
terminarza. Każdy `Decimal` i każda stawka podatkowa pochodzą z modułów
domenowych (`eliczydlo.core`, `eliczydlo.kpir`, `eliczydlo.uslugi`,
...) — test architektury (`src/tests/test_architektura.py`, reguła 3)
sprawdza to mechanicznie: `gui/**` nie wolno importować `decimal` ani
`eliczydlo.podatki.stawki_*`.

Uruchomienie: `python -m eliczydlo.gui` (`gui/__main__.py`)."""

from __future__ import annotations
