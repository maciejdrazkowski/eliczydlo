"""Dane daniny solidarnościowej: dochody źródeł i kwoty pomniejszające, w złotych, nieujemne."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DochodDaniny:
    # Dochód źródła przed stratą i odliczeniami. Dochody zwolnione z art. 27 ust. 8 nie wchodzą do tej kwoty.
    dochod: Decimal
    # Strata z art. 9 pomniejsza podstawę dopiero od 2027 r., więc w 2026 r. ta kwota się nie odlicza.
    straty: Decimal
    # Składki na ubezpieczenie społeczne wpisane w zeznaniu jako odliczone od tego dochodu.
    spoleczne: Decimal
    # Składka zdrowotna wpisana w zeznaniu jako odliczona od tego dochodu.
    zdrowotna: Decimal


@dataclass(frozen=True, slots=True)
class DaneDaniny:
    rok: int
    # Dochód ze skali, art. 27 ust. 1, 9 i 9a, przed stratą i odliczeniami.
    skala: DochodDaniny
    # Dochód z podatku liniowego, art. 30c ust. 1, przed stratą i odliczeniami.
    liniowy: DochodDaniny
    # Dochody z kapitałów po kosztach, art. 30b ust. 1, przed stratą z lat.
    kapitaly: Decimal
    # Strata z lat ubiegłych od dochodów z kapitałów; od 2027 r. pomniejsza kapitały.
    kapitaly_straty: Decimal
    # Dochody z art. 30b ust. 1a.
    kapitaly_1a: Decimal
    # Dochód z IP Box, art. 30ca ust. 3; wchodzi do podstawy dopiero od 2027 r.
    ip_box: Decimal
    # Dochód z zagranicznych jednostek kontrolowanych, art. 30f ust. 1.
    cfc: Decimal
    # Kwota pomniejszająca dochód z CFC, art. 30f ust. 5, tylko ta odliczona w zeznaniu.
    cfc_pomniejszenie: Decimal
