"""Dane importu towarów rozliczanego w deklaracji (art. 33a ustawy o VAT)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class DaneImportu33a:
    dlug_celny: date
    # Najstarsze zaświadczenie o braku zaległości. `None` znaczy, że nie złożono żadnego.
    zaswiadczenia: date | None
    # Oświadczenie zastępuje zaświadczenie (art. 33a ust. 2a).
    oswiadczenie: bool
    # Aktualne dokumenty u naczelnika zwalniają z zaświadczenia (art. 33a ust. 3).
    dokumenty_u_naczelnika: bool
    # Zgłoszenie przez przedstawiciela bezpośredniego albo pośredniego (art. 33a ust. 2 pkt 3).
    przedstawiciel: bool
    # Status upoważnionego przedsiębiorcy albo pozwolenie na uproszczenie
    # zastępuje przedstawiciela (art. 33a ust. 2d).
    aeo_lub_uproszczenie: bool
