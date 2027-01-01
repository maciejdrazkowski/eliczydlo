"""Dane ulgi B+R: koszty kwalifikowane i ich rodzaje, wejście reguły `pit.br_koszty`."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto


class RodzajKosztuBr(Enum):
    PRACA = auto()
    ZLECENIE = auto()
    MATERIALY = auto()
    SPRZET = auto()
    EKSPERTYZY = auto()
    APARATURA = auto()
    USLUGA_APARATURY = auto()
    PATENT = auto()
    PRACE_ROZWOJOWE = auto()
    AMORTYZACJA = auto()
    BUDYNKI_CBR = auto()
    USLUGI_CBR = auto()


@dataclass(frozen=True, slots=True)
class KosztBr:
    id: int
    rodzaj: RodzajKosztuBr
    # Koszt podatkowy przed podziałem, całej firmy.
    kwota: Decimal
    # Czas B+R w minutach, m² albo grosze części; 1, gdy całość.
    czesc_br: int
    # Ta sama miara dla całości; 1, gdy całość.
    calosc: int
    # Część już kwalifikowana, którą zwrócono w dowolnej formie.
    zwrocono: Decimal
    # Koszt wszedł do dochodu zwolnionego decyzją o wsparciu albo ze strefy.
    w_zwolnieniu: bool
    # Koszt odliczono już od podstawy.
    odliczony_inaczej: bool
    badania_podstawowe: bool
    # Umowa z podmiotem z art. 26e ust. 4.
    umowa_z_uczelnia: bool
    # Koszt poniesiony, gdy firma miała status centrum.
    w_statusie_cbr: bool
    # Udział z dnia kosztu; 1 i 1 u właściciela JDG.
    udzial_licznik: int
    udzial_mianownik: int


@dataclass(frozen=True, slots=True)
class KosztyBr:
    koszty: tuple[KosztBr, ...]
    # Odpowiedź roczna: None znaczy brak odpowiedzi.
    msp: bool | None
    # Art. 26e ust. 3h pkt 1 albo 2 w odpowiedzi rocznej.
    pomoc_wykluczona: bool
    # Przychód podatnika z całego źródła.
    przychod_dzialalnosci: Decimal
    # Koszty z ust. 3a przyjęte wcześniej w tym roku; 0 na początku.
    limit_cbr_zuzyty: Decimal
