"""Dane wejściowe stawki WNiP i wartości firmy KPiR. Bez SQL, reguł i odmów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.kpir.dane_srodki import RodzajWnip, SposobPowstania


@dataclass(frozen=True, slots=True)
class DaneWnip:
    """Pola przyjęcia składnika potrzebne do stawki. Brak odpowiedzi to `None`, nigdy domyślna wartość."""

    rodzaj: RodzajWnip
    # Okres podany przez podatnika w miesiącach; `None` to brak okresu.
    okres_miesiecy: int | None
    # Okres z umowy używania praw, liczy się tylko dla licencji na wyświetlanie filmów.
    okres_umowy_miesiecy: int | None
    # Tylko dla prawa do lokalu: `None` znaczy, że nie wiadomo, jak ustalono wartość.
    wartosc_z_22g_10: bool | None
    # Dzień nabycia z przyjęcia. Stawka go nie czyta, bo odpis liczy się od dnia ustalenia stawki.
    data_nabycia: date


@dataclass(frozen=True, slots=True)
class DaneWartosciFirmy:
    sposob_powstania_firmy: SposobPowstania
