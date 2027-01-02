"""Dane terminu dosłania faktury wystawionej offline: tryb, koniec przyczyny i komunikaty po wystawieniu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class TrybOffline(Enum):
    OFFLINE24 = auto()
    NIEDOSTEPNOSC = auto()
    AWARIA = auto()
    AWARIA_CALKOWITA = auto()


@dataclass(frozen=True, slots=True)
class KomunikatAwarii:
    # Dzień, w którym zamieszczono komunikat o wystąpieniu awarii.
    zamieszczono: date
    # Dzień zakończenia awarii z komunikatu. None znaczy, że awaria jeszcze trwa.
    koniec: date | None
    # Komunikat w środkach społecznego przekazu, a nie w Biuletynie Informacji Publicznej.
    srodki_przekazu: bool


@dataclass(frozen=True, slots=True)
class DaneDoslania:
    tryb: TrybOffline
    # Koniec niedostępności albo awarii, w której wystawiono fakturę. None znaczy, że trwa albo nie dotyczy.
    koniec_przyczyny: date | None
    # Komunikaty po wystawieniu i przed dosłaniem, rosnąco po dniu zamieszczenia.
    kolejne: tuple[KomunikatAwarii, ...]
