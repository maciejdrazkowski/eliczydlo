"""Dane wpisu do wykazu środków trwałych i wartości niematerialnych w ryczałcie, z § 8 ust. 1 rozporządzenia o ewidencji.

Kolejność pól jest częścią kontraktu. Odmowa `ryczalt.wykaz_brak_danych` wskazuje pierwsze brakujące pole w tej kolejności.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika


class SposobUzyskania(Enum):
    NABYCIE = "nabycie"
    WYTWORZENIE = "wytworzenie"


@dataclass(frozen=True, slots=True)
class DaneWykazu:
    rodzaj: RodzajSkladnika
    grupa: GrupaSkladnika
    sposob: SposobUzyskania
    niematerialny: bool
    amortyzowany: bool
    # `None` znaczy, że odpowiedzi nie wpisano. Dotyczy tylko spółdzielczego prawa do lokalu użytkowego.
    wartosc_z_art_22g_ust_10: bool | None
    # Dzień przyjęcia do używania. Wykaz zapisuje go jako dane z § 8 ust. 1 pkt 2 lit. e.
    przyjeto: date
    # Dzień wpisu do wykazu. Od niego zależy, które dane wykazu są wymagane.
    wprowadzono: date
    okreslenie: str | None
    kst: str | None
    wartosc_poczatkowa: Decimal | None
    stawka_amortyzacji: Decimal | None
    numer_dokumentu: str | None
    rodzaj_dokumentu: str | None
    # Dzień nabycia albo wytworzenia, zależnie od sposobu uzyskania.
    data_uzyskania: date | None
