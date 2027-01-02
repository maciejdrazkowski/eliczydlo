"""Dane informacji o cenach transferowych: zakres, wielkość firmy, złożenie i polecenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.moduly.cit.dane import Temat


class ZakresTpr(Enum):
    # Wartości są tekstem w śladzie. Nazwa mówi, których informacji nie zawiera składana informacja.
    PELNY = "pelny"
    BEZ_INFORMACJI_FINANSOWYCH = "bez_informacji_finansowych"
    TYLKO_TRANSAKCJE = "tylko_transakcje"


@dataclass(frozen=True, slots=True)
class DaneTpr:
    poczatek_roku: date
    koniec_roku: date
    # Obowiązek lokalnej dokumentacji z reguły cit.dokumentacja_tp, czyli ustalenie lokalna_wymagana.
    obowiazek_dokumentacji: bool
    # Transakcje kontrolowane zwolnione z dokumentacji z podmiotem powiązanym.
    transakcje_zwolnione: bool
    # None to wielkość nieustalona. Bez niej nie wolno ustalić zakresu pozostałych transakcji od 2026 r.
    mikro_lub_maly: bool | None


@dataclass(frozen=True, slots=True)
class OdpowiedziTpr:
    mikro_lub_maly: bool | None


# Kod tematu tworzy rodzaj `cit.tpr_wielkosc`, a wielkość firmy nie jest kwotą, więc nie ma pól kwotowych.
TEMAT_TPR: Temat[OdpowiedziTpr] = Temat(kod="tpr_wielkosc", typ=OdpowiedziTpr, kwoty=())


@dataclass(frozen=True, slots=True)
class PokazTpr:
    rok_koniec: date


@dataclass(frozen=True, slots=True)
class ZapiszWielkoscTpr:
    rok_koniec: date
    mikro_lub_maly: bool | None


@dataclass(frozen=True, slots=True)
class OdnotujTpr:
    rok_koniec: date
    zlozono: date
    identyfikator: str


@dataclass(frozen=True, slots=True)
class CofnijZlozenieTpr:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnietoZlozenieTpr:
    zlozenie_id: int
