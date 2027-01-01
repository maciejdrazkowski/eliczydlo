"""Dane reorganizacji spółki: przekształcenie, połączenie i podział, odpowiedzialność wspólników oraz polecenia odczytu planu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.slad import Ustalenie


class SpolkaDocelowa(Enum):
    KAPITALOWA = auto()
    OSOBOWA = auto()


class TrybPolaczenia(Enum):
    ZWYKLY = auto()
    MALE_SPOLKI_OSOB_FIZYCZNYCH = auto()
    INNY_UPROSZCZONY = auto()


class RodzajPodzialu(Enum):
    PRZEJECIE = auto()
    NOWE_SPOLKI = auto()
    PRZEJECIE_I_NOWA_SPOLKA = auto()
    WYDZIELENIE = auto()
    WYODREBNIENIE = auto()


@dataclass(frozen=True, slots=True)
class DanePrzeksztalceniaSpolki:
    # None w polu zawiadomienia znaczy, że jeszcze nie wysłano.
    uchwala: date
    pierwsze: date | None
    drugie: date | None
    dzieli_majatek_w_likwidacji: bool
    w_upadlosci: bool
    # None tylko w spółce z o.o., gdzie pytania o prowadzenie spraw nie ma.
    wszyscy_prowadza_sprawy: bool | None


@dataclass(frozen=True, slots=True)
class DaneWarunkowJdg:
    plan: bool
    opinia_bieglego: bool
    oswiadczenie: bool
    organy: bool
    akt_zalozycielski: bool


@dataclass(frozen=True, slots=True)
class SprawdzWarunkiJdg:
    # Polecenie niesie warunki i dzień wpisu do rejestru, od którego liczy się reguła.
    plan: bool
    opinia_bieglego: bool
    oswiadczenie: bool
    organy: bool
    akt_zalozycielski: bool
    planowany_wpis: date


@dataclass(frozen=True, slots=True)
class DaneOdpowiedzialnosci:
    dzien_przeksztalcenia: date
    docelowa: SpolkaDocelowa


@dataclass(frozen=True, slots=True)
class DanePolaczenia:
    tryb: TrybPolaczenia
    zgromadzenie: date
    sprzeciw_wspolnika: bool
    plan_na_stronie: bool
    # Dzień ogłoszenia albo udostępnienia planu na stronie, zależnie od `plan_na_stronie`.
    plan_jawny_od: date | None
    pierwsze: date | None
    drugie: date | None


@dataclass(frozen=True, slots=True)
class DanePodzialuSpolki:
    rodzaj: RodzajPodzialu
    uchwala: date
    plan_na_stronie: bool
    plan_jawny_od: date | None
    pierwsze: date | None
    drugie: date | None


@dataclass(frozen=True, slots=True)
class WynikPlanu:
    # Karta pokazuje zdanie i ustalenia reguły, w kolejności powstania.
    zdanie: str
    ustalenia: tuple[Ustalenie, ...]
