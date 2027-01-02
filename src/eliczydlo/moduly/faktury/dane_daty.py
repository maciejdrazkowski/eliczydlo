"""Dane dat faktury: sposób wystawienia oraz dni z KSeF i odbioru dla reguły dat."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.faktury.dane import SposobWystawienia


@dataclass(frozen=True, slots=True)
class DaneDatFaktury:
    sposob: SposobWystawienia
    # Dzień w Polsce, w którym faktura poszła do KSeF; None gdy nie przesłano.
    przeslano: date | None
    # Dzień w Polsce, w którym KSeF przydzielił numer; None gdy numeru nie ma.
    numer_nadano: date | None
    # Dzień faktycznego otrzymania poza KSeF; None gdy nie dotyczy albo nie wiadomo.
    otrzymano_poza_ksef: date | None
    # Nabywca z art. 106gb ust. 4, z którym uzgodniono inny sposób udostępnienia faktury.
    nabywca_ust4: bool
    # Komunikat o awarii zamieszczono po wystawieniu faktury offline24, w terminie jej dosłania.
    awaria_po_wystawieniu: bool
