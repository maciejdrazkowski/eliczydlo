"""Dane podziału wpłat na należność i odsetki: dług wejściowy i stan po podziale."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DlugWplat:
    # Należność po odjęciu części objętej decyzją, a termin po przesunięciu na dzień roboczy.
    kwota: Decimal
    termin: date
    # Po tym dniu odsetki przestają rosnąć. Wpłata późniejsza liczy się z tym dniem, bo odsetki już nie narastają.
    koniec_odsetek: date | None = None
    # Od tego długu odsetek się nie nalicza, więc cała wpłata idzie na należność.
    bez_odsetek_od_dlugu: bool = False


@dataclass(frozen=True, slots=True)
class StanWplat:
    # Należność, która zostaje do zapłaty na dzień podziału.
    pozostalo: Decimal
    # Odsetki do zapłaty na dzień podziału.
    odsetki: Decimal
    # Odsetki pokryte wpłatami, więc nie wchodzą już do kolejnego długu.
    zaplacono_odsetek: Decimal
    # Odcinki odsetek i zaliczenia wpłat, tak jak w stanie długu.
    obliczenia: tuple[Obliczenie, ...]
    # Prawdziwy dzień wpłaty, po której należność spadła do zera. Przy otwartej należności i przy zerowym długu to None.
    zalatwiono: date | None
