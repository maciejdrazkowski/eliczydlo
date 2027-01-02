"""Dane pism automatycznych w e-US, wpłat i korekt bez odsetek, żądania JPK i potwierdzeń monitoringu. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class DokumentZadany(Enum):
    KSIEGA = auto()
    # Faktura w KSeF, także wystawiona offline i VAT RR, nie podlega żądaniu JPK.
    FAKTURA_KSEF = auto()
    FAKTURA_POZA_KSEF = auto()
    DOKUMENT_MAGAZYNOWY = auto()


@dataclass(frozen=True, slots=True)
class DanePismaAutomatycznego:
    termin_zlozenia: date
    pelne_dane: bool
    # Zatwierdzenie przez podatnika przed akceptacją; `None`, gdy go nie było.
    zatwierdzono: date | None
    odrzucono: bool
    zlozono_inaczej: bool


@dataclass(frozen=True, slots=True)
class DaneWplatyPoAkceptacji:
    termin_platnosci: date
    # Okres bez odsetek z art. 35cc dotyczy tylko pisma zaakceptowanego automatycznie, a nie zatwierdzonego przez podatnika.
    zaakceptowane_automatycznie: bool
    # `None`, gdy informacja o wpłacie jeszcze nie została doręczona.
    doreczono_informacje: date | None
    # `None`, gdy podatnik jeszcze nie zapłacił.
    zaplacono: date | None


@dataclass(frozen=True, slots=True)
class DaneKorektyOrganu:
    termin_platnosci: date
    doreczono_korekte: date | None
    wlasna_korekta: date | None
    # Własna korekta zwalnia z odsetek tylko wtedy, gdy poprawia błąd urzędu w piśmie z e-US (art. 35cb ust. 1 i 3).
    korekta_poprawia_blad_organu: bool


@dataclass(frozen=True, slots=True)
class DaneZadaniaJpk:
    dzien: date
    dokument: DokumentZadany
    prowadzone_programem: bool


@dataclass(frozen=True, slots=True)
class PytanieBezOdsetek:
    # Dokładnie jedno pole jest ustawione: korekta organu albo wpłata po akceptacji.
    korekta: DaneKorektyOrganu | None
    wplata: DaneWplatyPoAkceptacji | None


@dataclass(frozen=True, slots=True)
class PotwierdzMonitoring:
    identyfikator: str
    rok: int


@dataclass(frozen=True, slots=True)
class PotwierdzonyMonitoring:
    id: int
    identyfikator: str
    rok: int
