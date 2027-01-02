"""Dane reguły oznaczenia płatności: co zapłacono, za jakie faktury i czy odbiorca jest czynnym podatnikiem VAT."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class DokumentPlacony(Enum):
    USTRUKTURYZOWANA = auto()
    OFFLINE24 = auto()
    NIEDOSTEPNOSC = auto()
    # Awaria nie jest w art. 108g ust. 1, więc faktura z awarii nie ma obowiązku.
    AWARIA = auto()
    POZA_KSEF = auto()


class SposobPlatnosci(Enum):
    PRZELEW = auto()
    INNY_Z_TYTULEM = auto()
    POLECENIE_ZAPLATY = auto()
    BEZ_TYTULU = auto()


@dataclass(frozen=True, slots=True)
class FakturaPlacona:
    dokument: DokumentPlacony
    # None znaczy, że numeru nie nadano albo nie jest znany.
    nr_ksef: str | None
    # Faktura nie weszła do KSeF przez komunikat z art. 106ne ust. 1 albo 3, więc obowiązku nie ma (art. 108g ust. 4).
    wstrzymana_komunikatem: bool


@dataclass(frozen=True, slots=True)
class DaneOznaczenia:
    sposob: SposobPlatnosci
    faktury: tuple[FakturaPlacona, ...]
    # Wykaz z art. 96b na dzień płatności. None znaczy, że tego dnia nie sprawdzono.
    odbiorca_czynny: bool | None
    # Czy nabywca, za którego płaci firma, jest czynny. None znaczy, że firma płaci za siebie.
    cudzy_nabywca_czynny: bool | None
    # Tylko gdy identyfikator obejmuje dokładnie te faktury.
    identyfikator_zbiorczy: str | None
