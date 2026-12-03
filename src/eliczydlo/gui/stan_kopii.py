"""Stan kopii ksiąg w oknie pracującym na serwerowej kopii (bez Qt).

Okno na laptopie czyta lokalną kopię bazy z serwera. Ten moduł opisuje, co o
tej kopii wie wątek okna (`gui.watek_zdalny`) i jak to pokazać człowiekowi:
skąd i z kiedy jest kopia, czy okno ma połączenie z serwerem, czy kopia mogła
się zestarzeć. Napis pigułki z wiekiem kopii składa `napis_pigulki`; sam
widżet (`gui.powloka.PasekKopii`) tylko go wyświetla.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Literal

__all__ = ["RodzajPigulki", "StanKopii", "napis_pigulki", "opis_wieku"]

RodzajPigulki = Literal["swieza", "uwaga", "odswiezanie"]


@dataclass(frozen=True)
class StanKopii:
    """Co okno wie o swojej kopii ksiąg.

    `pobrano`: chwila pobrania kopii z serwera (strefa UTC), `None`, gdy okna
    nie ma na czym pracować. `bez_polaczenia`: okno pracuje tylko do odczytu,
    bo nie ma połączenia z serwerem (zapisy są odmawiane). `nieaktualna`:
    ostatnia operacja mogła zmienić serwer, a kopii nie udało się odświeżyć.
    `odswiezanie`: kopia jest właśnie pobierana. `przyczyna`: zdanie o tym,
    dlaczego okno jest w stanie innym niż „świeża kopia"."""

    pobrano: datetime | None
    bez_polaczenia: bool = False
    nieaktualna: bool = False
    odswiezanie: bool = False
    przyczyna: str = ""


def opis_wieku(pobrano: datetime, teraz: datetime) -> str:
    """Wiek kopii słowami: „przed chwilą”, „5 min temu”, „3 godz. temu”,
    „2 dni temu”. Chwila z przyszłości (rozjazd zegarów) to „przed chwilą”."""
    sekundy = (teraz - pobrano).total_seconds()
    if sekundy < 60:
        return "przed chwilą"
    minuty = int(sekundy // 60)
    if minuty < 60:
        return f"{minuty} min temu"
    godziny = minuty // 60
    if godziny < 48:
        return f"{godziny} godz. temu"
    return f"{godziny // 24} dni temu"


def _chwila(pobrano: datetime, teraz: datetime, strefa: tzinfo | None) -> str:
    lokalna = pobrano.astimezone(strefa)
    dzis = teraz.astimezone(strefa).date()
    if lokalna.date() == dzis:
        return lokalna.strftime("%H:%M")
    return lokalna.strftime("%d.%m %H:%M")


def napis_pigulki(
    stan: StanKopii, teraz: datetime, strefa: tzinfo | None = None
) -> tuple[RodzajPigulki, str]:
    """Rodzaj pigułki i napis z wiekiem kopii. `strefa` `None` to strefa
    lokalna komputera; `teraz` musi mieć strefę (porównanie z `pobrano`)."""
    if stan.odswiezanie:
        return "odswiezanie", "Odświeżanie kopii…"
    if stan.pobrano is None:
        return "uwaga", "Brak kopii ksiąg"
    kopia = (
        f"kopia z {_chwila(stan.pobrano, teraz, strefa)} "
        f"({opis_wieku(stan.pobrano, teraz)})"
    )
    if stan.bez_polaczenia:
        return "uwaga", f"Bez połączenia, tylko do odczytu: {kopia}"
    if stan.nieaktualna:
        return "uwaga", f"Kopia mogła się zestarzeć, odśwież ją: {kopia}"
    return "swieza", f"Kopia z {_chwila(stan.pobrano, teraz, strefa)} ({opis_wieku(stan.pobrano, teraz)})"
