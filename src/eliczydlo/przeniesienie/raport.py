"""Raport przeniesienia: wynik `zbuduj` z dowodem, sprawami i pominiętymi tabelami.

Raport składa `budowa.zbuduj`. Użytkownik widzi go przed zatwierdzeniem, a `zatwierdz` porównuje
jego skrót z zapisanym stanem.
"""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.przeniesienie.cel import OdmowaPrzeniesienia, PrzyjetaRoznica, SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, Suma
from eliczydlo.przeniesienie.liczenie import ZmianaLiczenia


@dataclass(frozen=True, slots=True)
class Raport:
    skrot: str
    zgodny: bool
    pelny: bool
    brakujace_moduly: tuple[str, ...]
    tabele: tuple[DowodTabeli, ...]
    kontrole: tuple[Suma, ...]
    sprawy: tuple[SprawaPrzeniesienia, ...]
    przyjete: tuple[PrzyjetaRoznica, ...]
    pominiete: tuple[str, ...]
    zmiany: tuple[ZmianaLiczenia, ...]
    ostrzezenia: tuple[str, ...]
    # Odmowy z budowy, np. karta podatkowa. `wykonaj` odmawia, gdy raport je ma.
    odmowy: tuple[OdmowaPrzeniesienia, ...] = ()
    # Tabele z danymi, których moduł nie jest gotowy. Nie są w `tabele`, bo nie zostały porównane.
    niesprawdzone: tuple[str, ...] = ()
    # Odpowiedzi na sprawy, z którymi zbudowano raport. Zgoda bierze je stąd, więc zgoda i skrót mówią o tym samym.
    wybory: tuple[WyborSprawy, ...] = ()
