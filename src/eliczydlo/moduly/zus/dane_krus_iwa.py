"""Dane KRUS i ZUS-IWA: wejścia reguł i poleceń, potwierdzenie odpowiedzi firmy i wyniki odczytów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneKrus:
    ubezpieczony_od: date
    # Start działalności. Wznowienie po zawieszeniu i zmiana PKD też liczą się jako start (art. 5a ust. 2).
    start: date
    # None znaczy brak oświadczenia o kontynuowaniu ubezpieczenia.
    oswiadczenie: date | None
    # Ponad 1 ha przeliczeniowy albo dział specjalny (art. 5a ust. 1 pkt 2).
    prowadzi_rolnictwo: bool
    pracownik: bool
    emerytura_lub_renta: bool
    # Wspólnik spółki prawa handlowego i wolny zawód nie są pozarolniczą działalnością (art. 5a ust. 10).
    dzialalnosc_wylaczona: bool
    # None znaczy, że w poprzednim roku nie prowadził działalności, więc granicy nie ma czego sprawdzać.
    podatek_poprzedni: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneIwa:
    rok: int
    # Po jednej liczbie na każdy miesiąc zgłoszenia, bez miesięcy bez zgłoszeń. Liczy też właściciela i współpracującego.
    podlegajacy: tuple[int, ...]
    # None znaczy brak odpowiedzi firmy.
    zgloszony_caly_rok: bool | None
    zgloszony_w_styczniu: bool | None


@dataclass(frozen=True, slots=True)
class PotwierdzIwa:
    rok: int
    caly_rok: bool
    w_styczniu: bool


@dataclass(frozen=True, slots=True)
class CofnijPotwierdzenieIwa:
    rok: int
    powod: str


@dataclass(frozen=True, slots=True)
class SprawdzIwa:
    rok: int


@dataclass(frozen=True, slots=True)
class WynikKrus:
    trwa: bool
    # Kod pierwszego niespełnionego warunku, a pusty tekst, gdy KRUS trwa.
    powod: str
    zaswiadczenie_do: date
    # Tekst dopisany przez usługę, gdy oświadczenia jeszcze nie ma, a termin trwa.
    uwaga: str


@dataclass(frozen=True, slots=True)
class WynikIwa:
    obowiazek: bool
    do_potwierdzenia: bool
    liczba: int
    # Termin złożenia ZUS-IWA, gdy obowiązek jest.
    termin: date | None
