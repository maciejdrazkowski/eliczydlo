"""Dane zeznania liniowego PIT-36L: dochód, odliczenia, długi, podatek i wpłaty roku, po kwotach z usług."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.pit.dane_kwoty_zeznania import DaneZwrotow
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import KwotaUlgi
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny


@dataclass(frozen=True, slots=True)
class RozliczenieDlugow:
    # Złe długi roku z art. 26i. Zwiększenie dodaje się do podstawy, zmniejszenia ją obniżają,
    # a strata, która zostaje po długach, idzie do odliczenia w kolejnych latach.
    zwiekszenie: Decimal
    zmniejszenie_roku: Decimal
    zmniejszenie_z_lat: Decimal
    strata_po: Decimal


@dataclass(frozen=True, slots=True)
class DaneZeznaniaLiniowego:
    # Dochód i strata z działalności po zwolnieniach, przed odliczeniami.
    dochod_zrodla: Decimal
    strata_zrodla: Decimal
    # Dochód wyłączony do IP Box. Ujemna wartość to korekta w górę, więc jedyne pole, które może być ujemne.
    ip_wylaczony: Decimal
    # Doliczenie po zwolnieniu łączy się ze stratą, więc najpierw zmniejsza stratę, a dopiero potem wchodzi do dochodu.
    doliczenie_po_zwolnieniu: Decimal
    # Strata z lat ubiegłych odliczona w tym roku, tylko z działalności.
    strata_z_lat: Decimal
    # Składki i kwoty po limitach, które liczy usługa odliczeń składek, IKZE i darowizn.
    spoleczne: Decimal
    zdrowotna: Decimal
    ikze: Decimal
    darowizna: Decimal
    ulga_br: Decimal
    # Ulgi firmowe po policzeniu w usłudze ulg. Każda odlicza się od dochodu, który został po wcześniejszych odliczeniach.
    ulgi_firmowe: tuple[KwotaUlgi, ...]
    doliczenia_ulg: Decimal
    zwroty: DaneZwrotow
    ip_doliczenie_dochodu: Decimal
    ip_podatek_do_odliczenia: Decimal
    # None oznacza, że rozliczenia długów nie ma w tym roku.
    dlugi: RozliczenieDlugow | None
    kraje: tuple[PodatekZagraniczny, ...]
    ulga_abolicyjna: Decimal
    # Podatek od dochodu z IP Box, już w pełnych złotych, dopisywany do należności.
    podatek_ip: Decimal
    br_do_oddania: Decimal
    br_zwrot: Decimal
    zaliczki_nalezne: Decimal
    zaliczki_wplacone: Decimal
    # Podatek z utraty zwolnienia w grudniu i w pozostałych miesiącach, przed zaokrągleniem.
    podatek_po_utracie: Decimal
    # Część utraty, której termin zapłaty jest osobny, więc zeznanie rozlicza ją tylko w saldzie.
    utrata_z_wlasnym_terminem: Decimal
