"""Dane oznaczeń wpisu VAT: strona, rodzaj dowodu, kody ustaleń i to, co usługa zwraca. Bez reguł i bez SQL."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

# Kody ustaleń. Usługa zamienia je na pola wpisu, więc ich brzmienie jest częścią kontraktu z ewidencją.
NUMER_KSEF = "NUMER_KSEF"
OFF = "OFF"
BFK = "BFK"
DI = "DI"
FP = "FP"
RO = "RO"
WEW = "WEW"
VAT_RR = "VAT_RR"
MK = "MK"
IMP = "IMP"
# Brak typu dokumentu. Usługa zamienia go na None, bo pole typu we wpisie jest wtedy puste.
BRAK = "BRAK"


class Strona(Enum):
    SPRZEDAZ = auto()
    ZAKUP = auto()


class Dowod(Enum):
    FAKTURA = auto()
    FAKTURA_DO_PARAGONU = auto()
    ZBIORCZY_KASA = auto()
    WEWNETRZNY = auto()
    FAKTURA_RR = auto()
    IMPORT = auto()
    INNY = auto()


@dataclass(frozen=True, slots=True)
class DaneOznaczen:
    strona: Strona
    dowod: Dowod
    # None: numeru nie nadano do dnia przesłania ewidencji.
    nr_ksef: str | None
    # True: faktura elektroniczna albo papierowa wystawiona poza KSeF.
    poza_ksef: bool
    # True: faktura wystawiona w awarii KSeF, numeru jeszcze nie ma.
    offline: bool
    # True: faktura wydana poza KSeF w trybie offline albo przy niedostępności KSeF.
    offline_inny: bool
    # True: faktura elektroniczna albo papierowa wystawiona przy użyciu kasy.
    faktura_z_kasy: bool
    # Kody z vat.gtu po przecinku, dla całej faktury. None: towar poza grupami.
    grupa_gtu: str | None
    # Art. 32 ust. 2 pkt 1. None: nie wiadomo, bo nie podano.
    powiazanie: bool | None
    # True: powiązanie tylko przez Skarb Państwa, wyłączone z § 10 ust. 4b.
    tylko_skarb_panstwa: bool
    metoda_kasowa_sprzedawcy: bool


@dataclass(frozen=True, slots=True)
class KodyWpisu:
    off: bool
    bfk: bool
    # None: dokument nie ma typu.
    typ_dokumentu: str | None
    tp: bool
    oznaczenia: tuple[str, ...]
