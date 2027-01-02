"""Koszty samochodów osobowych CIT: rodzaje, dane odpisu, składki, opłat i używania oraz polecenia usługi.

Limity i stawki są w `przepisy/dane/cit.toml`, a reguły liczy `reguly_samochody`. Polecenie formularza jest płaskie,
bo deklaracja operacji nie zagnieżdża dataklas w polu `X | None`, a pola rodzaju są od siebie niezależne.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane_roznice import ZapisanaRoznica


class KategoriaSamochodu(Enum):
    ELEKTRYCZNY_WODOROWY = "elektryczny_wodorowy"
    NISKOEMISYJNY = "niskoemisyjny"
    POZOSTALY = "pozostaly"


class DowodEmisji(Enum):
    CEP = "cep"
    SWIADECTWO_ZGODNOSCI = "swiadectwo_zgodnosci"
    INDYWIDUALNE_DOPUSZCZENIE = "indywidualne_dopuszczenie"
    DOKUMENT_TDT = "dokument_tdt"


class RodzajUmowySamochodu(Enum):
    LEASING = "leasing"
    NAJEM_LUB_PODOBNA = "najem_lub_podobna"


class RodzajKosztuSamochodu(Enum):
    UBEZPIECZENIE = "ubezpieczenie"
    OPLATA = "oplata"
    UZYWANIE = "uzywanie"


@dataclass(frozen=True, slots=True)
class DaneSamochodOdpis:
    # Odpis podatkowy to odpis po odjęciu części sfinansowanej z nadwyżką zapisaną przy odpisie.
    wartosc_poczatkowa: Decimal
    odpis: Decimal
    kategoria: KategoriaSamochodu
    data_wprowadzenia: date
    oddawany_w_najem: bool
    dowod_emisji: DowodEmisji | None = None
    elektryczny_po_zgodzie_ke: bool | None = None


@dataclass(frozen=True, slots=True)
class DaneUbezpieczeniaSamochodu:
    skladka: Decimal
    wartosc_ubezpieczenia: Decimal


@dataclass(frozen=True, slots=True)
class DaneOplatySamochodu:
    umowa: RodzajUmowySamochodu
    krocej_niz_6_miesiecy: bool
    kategoria: KategoriaSamochodu
    dowod_emisji: DowodEmisji | None
    splata_wartosci: Decimal
    pozostala_oplata: Decimal
    eksploatacja: Decimal
    wartosc_samochodu: Decimal
    wartosc_ubezpieczenia: Decimal | None
    uzytek_mieszany: bool


@dataclass(frozen=True, slots=True)
class DaneUzywaniaSamochodu:
    wydatki: Decimal
    tylko_firmowo: bool
    ewidencja_vat: bool
    zwolniony_z_ewidencji: bool


@dataclass(frozen=True, slots=True)
class DodajKosztSamochodu:
    # Pola rodzaju są puste, gdy nie dotyczą wybranego rodzaju. Usługa sprawdza komplet pól tego rodzaju.
    rodzaj: RodzajKosztuSamochodu
    data_ujecia: date
    opis: str
    dekret_id: int | None = None
    skladka: Decimal | None = None
    wartosc_ubezpieczenia: Decimal | None = None
    umowa: RodzajUmowySamochodu | None = None
    krocej_niz_6_miesiecy: bool | None = None
    kategoria_samochodu: KategoriaSamochodu | None = None
    dowod_emisji: DowodEmisji | None = None
    splata_wartosci: Decimal | None = None
    pozostala_oplata: Decimal | None = None
    eksploatacja: Decimal | None = None
    wartosc_samochodu: Decimal | None = None
    uzytek_mieszany: bool | None = None
    wydatki: Decimal | None = None
    tylko_firmowo: bool | None = None
    ewidencja_vat: bool | None = None
    zwolniony_z_ewidencji: bool | None = None


@dataclass(frozen=True, slots=True)
class ZapiszDowodSamochodu:
    # `dzien` to dzień wprowadzenia samochodu, którego dotyczy dowód. Odpis szuka dowodu pod tym samym dniem.
    srodek_id: int
    dzien: date
    dowod_emisji: DowodEmisji | None
    elektryczny_po_zgodzie_ke: bool | None


@dataclass(frozen=True, slots=True)
class ZapisanyDowodSamochodu:
    srodek_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class WynikKosztuSamochodu:
    # Nadwyżka zero nie tworzy wiersza różnicy, więc `roznica` jest pusty i wynik niesie tylko uwagę.
    roznica: ZapisanaRoznica | None
    nadwyzka: Decimal
    uwagi: tuple[str, ...]
