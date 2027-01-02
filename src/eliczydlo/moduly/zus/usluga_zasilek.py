"""Zasiłek macierzyński właściciela z kwot wpisanych w składce zdrowotnej: okna miesięcy, które zachodzą na okres."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.zus.dane_zdrowotna import RODZAJ_WPISOW, KodKwoty, ZasilekMacierzynski
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres

_KOD = KodKwoty.ZASILEK_MACIERZYNSKI.name.lower()


def zasilek_macierzynski(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[ZasilekMacierzynski, ...]:
    # Okno to cały wpis, także gdy zachodzi tylko częścią okresu. Przycięcie zrobi wołający.
    wiersze = sorted(
        (w for w in usluga_zapisy.kwoty_wpisane(k, RODZAJ_WPISOW, okres, osoba_id) if w.kod == _KOD),
        key=lambda w: (w.okres.od, w.id),
    )
    return tuple(
        ZasilekMacierzynski(od=w.okres.od, do=w.okres.do, kwota_miesieczna=w.kwota) for w in wiersze
    )
