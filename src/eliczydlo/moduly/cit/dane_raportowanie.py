"""Dane informacji o grupie podmiotów (CbCR) i informacji o schemacie podatkowym (MDR) oraz najwcześniejsze zdarzenie MDR."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class WalutaSprawozdania(Enum):
    # Złotówkowe sprawozdanie grupy porównuje się z progiem w złotych, każde inne z progiem w euro.
    ZLOTY = auto()
    INNA = auto()


class RolaMdr(Enum):
    PROMOTOR = auto()
    KORZYSTAJACY = auto()


class InformacjaPromotora(Enum):
    # Stan `POINFORMOWANY_O_OBOWIAZKU` z modułu ordynacja przychodzi tutaj jako O_OBOWIAZKU.
    BRAK = auto()
    NSP_ALBO_DOWOD_ZGLOSZENIA = auto()
    O_OBOWIAZKU = auto()


@dataclass(frozen=True, slots=True)
class DaneCbcr:
    jednostka_dominujaca_w_polsce: bool
    # None oznacza brak odpowiedzi, a reguła odmawia zamiast zgadywać.
    jednostki_w_roznych_panstwach: bool | None
    waluta: WalutaSprawozdania
    # Przychody z roku poprzedzającego koniec roku sprawozdawczego, w tej walucie, w której grupa sporządza sprawozdanie.
    przychody_zl: Decimal | None
    przychody_euro: Decimal | None
    rozpoczete_miesiace: int
    koniec_roku_sprawozdawczego: date


@dataclass(frozen=True, slots=True)
class DaneMdr:
    rola: RolaMdr
    informacja_promotora: InformacjaPromotora
    # Dzień, w którym promotor poinformował korzystającego. Brak dnia przy O_OBOWIAZKU zostawia termin od zdarzenia.
    dzien_informacji: date | None
    udostepniono: date | None
    przygotowano: date | None
    pierwsza_czynnosc: date | None


def najwczesniejsze_zdarzenie(d: DaneMdr) -> date | None:
    """Najwcześniejsza z dat, od których biegnie termin. Brak wszystkich dat to None, a nie dzień dzisiejszy."""
    zdarzenia = [z for z in (d.udostepniono, d.przygotowano, d.pierwsza_czynnosc) if z is not None]
    return min(zdarzenia, default=None)
