"""Odczyt środków trwałych po fakturze zakupu. Niczego nie zapisuje.

Odczyt jest osobno, bo reguły zakupu w innych modułach go potrzebują, a nie mogą ciągnąć całej usługi środków.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst


def srodek_z_faktury(k: Kontekst, faktura_zakupu_id: int) -> bool:
    """Czy faktura zakupu jest już przyjęta jako środek trwały w niewycofanej kartotece.

    Dotyczy całej faktury i nie zależy od rodzaju księgi, bo ewidencję środków prowadzi też ryczałt i spółka.
    """
    (istnieje,) = k.conn.execute(
        "SELECT EXISTS (SELECT 1 FROM srodek_trwaly WHERE faktura_zakupu_id = ? AND wycofano IS NULL)",
        (faktura_zakupu_id,),
    ).fetchone()
    return bool(istnieje)
