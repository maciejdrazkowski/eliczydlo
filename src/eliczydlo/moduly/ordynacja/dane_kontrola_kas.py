"""Dane kontroli celno-skarbowej i korekty w jej trakcie: rodzaje, wpis, polecenia i wyniki. Żadnych reguł ani SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania
from eliczydlo.silnik.okres import Okres


class KoniecKontroliKas(Enum):
    # Wartość to zapis w bazie, zgodny z ograniczeniem CHECK w migracji.
    WYNIK = "wynik"
    ZAWIADOMIENIE = "zawiadomienie"


class PrzyczynaKorektyKas(Enum):
    # Brak przyczyny znaczy, że kontrola celno-skarbowa nie zamyka korekty.
    BRAK = auto()
    PO_TERMINIE_KAS = auto()
    PRZEKSZTALCONA = auto()


@dataclass(frozen=True, slots=True)
class KontrolaKas:
    id: int
    podatek: PodatekPostepowania
    okres: Okres
    doreczono_upowaznienie: date
    # Dzień doręczenia wyniku albo zawiadomienia o uwzględnieniu; None: kontrola trwa.
    zakonczono: date | None
    koniec: KoniecKontroliKas | None
    # Tylko przy WYNIK.
    nieprawidlowosci: bool | None
    # Doręczenie zawiadomienia, że urząd uwzględnił korektę złożoną po wyniku.
    uwzgledniono: date | None
    # Doręczenie postanowienia o przekształceniu w postępowanie podatkowe.
    przeksztalcono: date | None


@dataclass(frozen=True, slots=True)
class DaneKorektyKas:
    dzien: date
    kontrola: KontrolaKas


@dataclass(frozen=True, slots=True)
class ZapiszKontroleKas:
    podatek: PodatekPostepowania
    od_miesiaca: str
    do_miesiaca: str
    organ: str
    doreczono_upowaznienie: date


@dataclass(frozen=True, slots=True)
class ZakonczKontroleKas:
    kontrola_id: int
    zakonczono: date
    koniec: KoniecKontroliKas
    nieprawidlowosci: bool | None


@dataclass(frozen=True, slots=True)
class UzupelnijKontroleKas:
    kontrola_id: int
    uwzgledniono: date | None
    przeksztalcono: date | None


@dataclass(frozen=True, slots=True)
class WycofajKontroleKas:
    kontrola_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazKontroleKas:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class WierszKontroliKas:
    id: int
    podatek: PodatekPostepowania
    okres: Okres
    doreczono_upowaznienie: date
    zakonczono: date | None
    koniec: KoniecKontroliKas | None
    nieprawidlowosci: bool | None
    uwzgledniono: date | None
    przeksztalcono: date | None
    # Ostatni dzień na korektę liczony dzisiaj; None, gdy korekta nie ma terminu.
    korekta_do: date | None


@dataclass(frozen=True, slots=True)
class ListaKontroliKas:
    wiersze: tuple[WierszKontroliKas, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikKontroliKas:
    # Numer potrzebny do cofnięcia: operacja czyta pole `id` z wyniku.
    id: int
    kontrola: KontrolaKas
    zdanie: str
