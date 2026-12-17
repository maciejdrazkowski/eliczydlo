"""terminarz: katalog terminów ustawowych cyklicznych i jednorazowych
 — moduł domenowy, bez zależności od `gui` ani
od żadnego innego modułu domenowego (reguły prawne żyją
w domenie, nie w widgecie).

Publiczne API: `najblizsze(od_daty) -> list[Termin]` — patrz
`eliczydlo.terminarz.model`. Święta ustawowe i Wielkanoc liczone
algorytmicznie (`eliczydlo.terminarz.swieta`), nie wpisane jako lista
dat na sztywno — program ma działać w 2027 i w kolejnych latach bez
corocznej poprawki.
"""

from __future__ import annotations

from eliczydlo.terminarz.model import (
    Termin,
    najblizsze,
    przesun_na_dzien_roboczy,
    roczne_kpir,
    tpr_jdg,
    tpr_spolka,
    wystapienia,
)
from eliczydlo.terminarz.swieta import swieta_ustawowe, wielkanoc

__all__ = [
    "Termin",
    "najblizsze",
    "przesun_na_dzien_roboczy",
    "roczne_kpir",
    "tpr_jdg",
    "tpr_spolka",
    "wystapienia",
    "swieta_ustawowe",
    "wielkanoc",
]
