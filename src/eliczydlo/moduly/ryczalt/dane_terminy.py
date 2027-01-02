"""Dane zobowiązań ryczałtu: klucze, nazwy i okna, z których liczy się terminy.

Terminy same są w przepisach i w regułach (`reguly_oswiadczenia`, `reguly_przychod`). Tu są tylko etykiety pozycji
i dane pomocnicze, które usługa składa z rdzenia.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ryczalt.dane_oswiadczenia import RodzajOswiadczenia

KLUCZ_OSWIADCZENIA = "ryczalt.oswiadczenie"
KLUCZ_OSWIADCZENIA_MALZONKOW = "ryczalt.oswiadczenie_malzonkow"
KLUCZ_WPISU = "ryczalt.wpis_ewidencji"

NAZWA_OSWIADCZENIA = "Oświadczenie o ryczałcie"
NAZWA_OSWIADCZENIA_MALZONKOW = "Oświadczenie małżonków o najmie"

# Encje są tekstem, bo oświadczenie dotyczy roku, a wpis miesiąca. W spółce dochodzi osoba wspólnika.
ENCJA_ROK = "ryczalt_rok"
ENCJA_NAJEM = "ryczalt_najem"
ENCJA_MIESIAC = "ryczalt_miesiac"

# Rodzaj i kod oświadczenia o formie opodatkowania zapisuje moduł pit. Kod ryczałtu to wartość jego rodzaju.
RODZAJ_FORMY = "pit.forma"
KOD_RYCZALTU = RodzajOswiadczenia.RYCZALT.value

# Kody wartości ustalenia najmu małżonków, po których widać oświadczenie całości najmu.
WARTOSCI_CALOSCI_NAJMU = ("calosc_podatnik", "calosc_malzonek")


@dataclass(frozen=True, slots=True)
class OknoRyczaltu:
    """Okno jednej osoby (albo firmy JDG, `osoba_id` i `wspolnik_id` są puste), w którym liczy się ryczałt.

    `ryczalt` mówi, czy w tym oknie forma to ryczałt. Sąsiednie okna ryczałtu tworzą jedną pozycję w czasie.
    """

    osoba_id: int | None
    wspolnik_id: str | None
    od: date
    do: date | None
    ryczalt: bool
