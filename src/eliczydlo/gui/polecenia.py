"""Reeksport `eliczydlo.klienci.polecenia` (warstwa wspólna).

Adaptery przeniesiono bez zmiany treści do `klienci/polecenia.py`, bo
wołają je także strona i proces kolejki, które nie mogą zależeć od
pakietu okna. Ten moduł zostaje, żeby ekrany i testy importujące
`eliczydlo.gui.polecenia` działały bez zmian.

`sys.modules` wskazuje pod tą nazwą TEN SAM obiekt modułu co
`eliczydlo.klienci.polecenia`. Zwykły `from … import *` dałby drugą
przestrzeń nazw: `monkeypatch.setattr(polecenia, "x", …)` w testach okna
podmieniałby wtedy nazwę w kopii, a adaptery wołające się nawzajem
widziałyby oryginał. Import gwiazdkowy zostaje dla `mypy`, który
`sys.modules` nie śledzi."""

from __future__ import annotations

import sys

from eliczydlo.klienci import polecenia as _polecenia
from eliczydlo.klienci.polecenia import *  # noqa: F401,F403

sys.modules[__name__] = _polecenia
