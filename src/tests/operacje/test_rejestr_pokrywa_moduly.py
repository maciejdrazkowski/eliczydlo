"""Każda Operacja zadeklarowana w module `operacje*.py` pakietu `eliczydlo.moduly` jest w rejestrze programu.

Operacja spoza rejestru leży w pliku i nie istnieje dla użytkownika, więc test czyta same moduły, a nie listę ze spisu.
Porównanie idzie po tożsamości obiektu, bo rejestr przechowuje dokładnie te same obiekty, które deklaruje moduł.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from eliczydlo import moduly
from eliczydlo.operacje.deklaracja import Operacja
from eliczydlo.operacje.rejestr import REJESTR


def _moduly_operacji() -> list[ModuleType]:
    nazwy = [
        info.name
        for info in pkgutil.walk_packages(moduly.__path__, moduly.__name__ + ".")
        if info.name.rpartition(".")[2].startswith("operacje")
    ]
    return [importlib.import_module(nazwa) for nazwa in sorted(nazwy)]


def _zadeklarowane(modul: ModuleType) -> list[Operacja[object, object, object, object]]:
    # Operacja może stać samodzielnie albo w krotce, np. OPERACJE_ROK, więc sprawdzam obie formy
    znalezione: list[Operacja[object, object, object, object]] = []
    for wartosc in vars(modul).values():
        if isinstance(wartosc, Operacja):
            znalezione.append(wartosc)
        elif isinstance(wartosc, tuple):
            znalezione.extend(op for op in wartosc if isinstance(op, Operacja))
    return znalezione


def _poza_rejestrem() -> list[str]:
    w_rejestrze = {id(op) for op in REJESTR.wszystkie()}
    return [
        f"{modul.__name__}:{op.klucz}"
        for modul in _moduly_operacji()
        for op in _zadeklarowane(modul)
        if id(op) not in w_rejestrze
    ]


def test_kazda_operacja_modulu_jest_w_rejestrze() -> None:
    assert _poza_rejestrem() == []


def test_skan_widzi_operacje_z_pliku_dokumentacji_tp() -> None:
    # Pusty skan przeszedłby test wyżej, więc sprawdzam, że znalazł operacje z pliku, który wcześniej nie był podpięty
    znalezione = {op.klucz for modul in _moduly_operacji() for op in _zadeklarowane(modul)}
    assert "cit.dokumentacja_tp_dane" in znalezione
    assert "cit.transakcja_tp_dodaj" in znalezione
