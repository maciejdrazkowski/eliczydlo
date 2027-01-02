"""Stan dokumentu rocznego: czy plik jest i czy został złożony. Czyta deklaracje, niczego nie zapisuje.

Moduły tematyczne importują ten plik, więc nie może importować usługi spraw rocznych.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ordynacja.dane_sprawy_roczne import StanRoczny
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class StanDokumentu:
    # None: pliku nie ma.
    stan: StanRoczny | None
    zlozono: date | None


def stan_dokumentu(k: Kontekst, rodzaj: str, okres: Okres, osoba_id: int | None) -> StanDokumentu:
    wersje = rdzen_usluga.deklaracje(k, rodzaj, okres, osoba_id)
    if not wersje:
        return StanDokumentu(stan=None, zlozono=None)
    # Liczy się ostatnia wersja. Niezłożona korekta po złożonym zeznaniu wymaga złożenia, więc nie jest zrobiona.
    ostatnia = wersje[-1]
    if ostatnia.zlozono is None:
        return StanDokumentu(stan=StanRoczny.PLIK_ZAPISANY, zlozono=None)
    return StanDokumentu(stan=StanRoczny.ZROBIONE, zlozono=ostatnia.zlozono)
