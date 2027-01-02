"""Dane wejścia tytułu ubezpieczeń i granicy 26 lat: kształty, które składa usługa z umowy, pozycji listy i kartoteki osoby."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane import TytulObcy
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy


@dataclass(frozen=True, slots=True)
class DaneStudenta:
    data_urodzenia: date
    dzien: date


@dataclass(frozen=True, slots=True)
class DaneTytulu:
    rodzaj: RodzajUmowy
    wynagradzany: bool
    # Podstawa składek z tej umowy w miesiącu wypłaty, razem z tą wypłatą.
    podstawa: Decimal
    # Praca dla własnego pracodawcy: wspólny dzień z etatem albo umowa na rzecz pracodawcy z etatem.
    wlasny_pracodawca: bool
    uczen_lub_student: bool
    umowa_uaktywniajaca: bool
    data_urodzenia: date
    prawo_do_emerytury: bool
    tytul_obcy: TytulObcy
    # Podstawa z drugiego tytułu w przeliczeniu na miesiąc. `None` znaczy, że nikt jej nie podał.
    podstawa_innego_tytulu: Decimal | None
    dzialalnosc_ulgowa: bool
    # Czy działalność zaczęła się przed zleceniem. `None` to brak odpowiedzi, a wtedy program nie zgaduje.
    dzialalnosc_wczesniejsza: bool | None
    dobrowolne_er: bool
    dobrowolne_chorobowe: bool
