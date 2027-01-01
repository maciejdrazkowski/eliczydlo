"""Rejestr operacji: klucz jest unikalny i zaczyna się od modułu z listy zamkniętej, a cofanie wskazuje istniejące pola."""

from __future__ import annotations

import dataclasses
import typing
from types import ModuleType
from typing import Any

from eliczydlo.moduly import spis
from eliczydlo.operacje.deklaracja import Operacja, typy_pol

# Lista zamknięta modułów, jak w spisie. `przeniesienie` to operacje przejścia ze starego programu.
PRZEDROSTKI: frozenset[str] = frozenset(
    {
        "rdzen",
        "pit",
        "ryczalt",
        "kpir",
        "vat",
        "faktury",
        "bank",
        "place",
        "zus",
        "ksiegi",
        "cit",
        "pcc",
        "ordynacja",
        "doradca",
        "przeniesienie",
    }
)

# Operacja jest niezmienna względem D, W, R i P, bo każdy parametr występuje i we wejściu, i w wyniku.
# Żaden konkretny typ (ani Never, ani object) nie przyjmie więc wszystkich operacji naraz. Typy każdej
# operacji sprawdza deklaracja w swoim module, a rejestr przechowuje je już bez parametrów.
type OperacjaRejestru = Operacja[Any, Any, Any, Any]


class Rejestr:
    """Operacje z podanych modułów po kluczu. Zła deklaracja zatrzymuje się już przy budowie."""

    __slots__ = ("moduly", "_operacje")

    def __init__(self, moduly: tuple[ModuleType, ...]) -> None:
        self.moduly = moduly
        operacje = tuple(op for modul in moduly for op in modul.OPERACJE)
        # Kontrola działa przy budowie, więc zła deklaracja nie dochodzi do wejść CLI ani strony
        self._operacje = _sprawdz(operacje)

    def wszystkie(self) -> tuple[OperacjaRejestru, ...]:
        return tuple(self._operacje.values())

    def operacja(self, klucz: str) -> OperacjaRejestru:
        return self._operacje[klucz]


def _sprawdz(operacje: tuple[OperacjaRejestru, ...]) -> dict[str, OperacjaRejestru]:
    po_kluczu: dict[str, OperacjaRejestru] = {}
    for op in operacje:
        if op.klucz in po_kluczu:
            raise ValueError(f"Powtórzony klucz operacji {op.klucz}")
        modul, kropka, _ = op.klucz.partition(".")
        if not kropka or modul not in PRZEDROSTKI:
            raise ValueError(f"Klucz {op.klucz} ma przedrostek spoza listy modułów")
        po_kluczu[op.klucz] = op
    for op in operacje:
        if op.cofa_operacja is not None:
            _sprawdz_cofniecie(op, po_kluczu)
        for klucz in op.po_niepewnym:
            if klucz not in po_kluczu:
                raise ValueError(f"Operacja {op.klucz} ma w po_niepewnym nieznany klucz {klucz}")
            # Operacja sprawdzająca musi umieć odczytać wynik, inaczej nie ma czym zdjąć blokady
            if po_kluczu[klucz].stan_wyniku is None:
                raise ValueError(f"Operacja {klucz} sprawdza wynik po niepewnym wysłaniu, więc musi mieć stan_wyniku")
    return po_kluczu


def _sprawdz_cofniecie(op: OperacjaRejestru, po_kluczu: dict[str, OperacjaRejestru]) -> None:
    cofa = op.cofa_operacja
    if cofa is None:
        return
    cel = po_kluczu.get(cofa.operacja)
    if cel is None:
        raise ValueError(f"Operacja {op.klucz} cofa nieznany klucz {cofa.operacja}")
    pola_polecenia = typy_pol(cel.polecenie)
    pola_wyniku = typy_pol(_typ_wyniku(op))
    for pole_polecenia, pole_wyniku in ((cofa.pole_polecenia, cofa.pole_wyniku), *cofa.dodatkowe):
        if pole_polecenia not in pola_polecenia:
            raise ValueError(f"Operacja {cofa.operacja} nie ma pola {pole_polecenia} do cofnięcia {op.klucz}")
        if pole_wyniku not in pola_wyniku:
            raise ValueError(f"Wynik operacji {op.klucz} nie ma pola {pole_wyniku} do cofnięcia")


def _typ_wyniku(op: OperacjaRejestru) -> type:
    adnotacje: dict[str, object] = typing.get_type_hints(op.wykonaj)
    wynik = adnotacje.get("return")
    if not (isinstance(wynik, type) and dataclasses.is_dataclass(wynik)):
        raise ValueError(f"Operacja {op.klucz} ma cofanie, a jej wynik nie jest dataklasą")
    return wynik


REJESTR = Rejestr(moduly=spis.MODULY_OPERACJI)
