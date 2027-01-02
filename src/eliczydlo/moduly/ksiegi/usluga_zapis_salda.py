"""Zapis salda: szuka czynnego dekretu po numerze dowodu, żeby ta sama sprawa nie była księgowana dwa razy.

Czynny dekret to zwykły zapis, którego żaden storno nie odwraca. Czyta tylko listę dekretów okresu, bez zapisu.
"""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.dane_zestawienie import DekretOkresu
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu


def czynny_dekret(dekrety: tuple[DekretOkresu, ...], numer_dowodu: str) -> DekretOkresu | None:
    # Storno wskazuje dekret, który odwraca, więc taki dekret przestaje być czynny.
    odwrocone = {d.koryguje_id for d in dekrety if d.rodzaj_zapisu is RodzajZapisu.STORNO}
    for dekret in reversed(dekrety):
        if dekret.rodzaj_zapisu is RodzajZapisu.STORNO or dekret.id in odwrocone:
            continue
        if dekret.numer_dowodu == numer_dowodu:
            return dekret
    return None
