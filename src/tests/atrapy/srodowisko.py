"""Środowisko strony dla testów, które nie wołają żadnej operacji.

Rejestr jest pusty, a baza firmy idzie tak samo jak w programie (`baza_firmy`), więc tryb KOPIA czyta plik kopii
przez tę samą podmianę co w produkcji. Dane są fikcyjne, katalog danych to katalog tymczasowy testu.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar


def srodowisko_bez_operacji(katalog_danych: Path) -> Srodowisko:
    """Środowisko z pustym rejestrem, bez portów i z prawdziwą ścieżką bazy firmy."""
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("Europe/Warsaw"))),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=katalog_danych,
        baza=baza_firmy,
    )
