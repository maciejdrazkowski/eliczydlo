"""Dane kursu do VAT: zasada kursu, dzień obowiązku, polecenie korekty i zmiana zasady kursu.

Przeliczenie kwot w walucie obcej idzie według art. 31a i 31b ustawy o VAT. Zasadę kursu trzyma ustawienie rdzenia,
a brak wiersza w tym ustawieniu znaczy kurs NBP.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from typing import assert_never

# Klucz ustawienia rdzenia z zasadą kursu do VAT.
KLUCZ_ZASADY = "vat.kurs_zasada"


class ZasadaKursu(Enum):
    NBP = auto()
    EBC = auto()
    PODATEK_DOCHODOWY = auto()


class ZmianaPodstawy(Enum):
    # BRAK: zwykła transakcja. ZMIANA: zmiana kwot w walucie po wystawieniu faktury, art. 31b ust. 1.
    # OPUST_ZBIORCZY: faktura korygująca zbiorcza, art. 106j ust. 3.
    # OPUST_NABYCIE: opust przy nabyciu, art. 31b ust. 3.
    BRAK = auto()
    ZMIANA = auto()
    OPUST_ZBIORCZY = auto()
    OPUST_NABYCIE = auto()


@dataclass(frozen=True, slots=True)
class DaneKursu:
    zasada: ZasadaKursu
    obowiazek: date
    faktura: date | None
    przychod: date | None
    transakcja_w_dochodowym: bool
    zmiana: ZmianaPodstawy
    kurs_z_korekty: bool
    kurs_opustu: ZasadaKursu | None
    pierwotny_dzien: date | None
    pierwotna_zasada: ZasadaKursu | None
    kurs_celny_wybrany: bool


@dataclass(frozen=True, slots=True)
class DaneZmianyZasady:
    obecna: ZasadaKursu
    nowa: ZasadaKursu
    # Początek okna obecnej zasady. Bez okna na dzień wniosku usługa podaje dzień wniosku.
    obecna_od: date
    # Pierwszy dzień po ostatniej zasadzie dochodowej, None, gdy zasady dochodowej jeszcze nie było.
    poczatek_po_dochodowej: date | None
    wniosek: date


@dataclass(frozen=True, slots=True)
class ZmienZasadeKursu:
    zasada: ZasadaKursu
    wniosek: date


@dataclass(frozen=True, slots=True)
class ZmienionaZasada:
    zasada: ZasadaKursu
    obowiazuje_od: date
    najwczesniejsza_zmiana: date | None


def wartosc_ustawienia(zasada: ZasadaKursu) -> str:
    match zasada:
        case ZasadaKursu.NBP:
            return "nbp"
        case ZasadaKursu.EBC:
            return "ebc"
        case ZasadaKursu.PODATEK_DOCHODOWY:
            return "podatek_dochodowy"
        case _:
            assert_never(zasada)


def zasada_z_ustawienia(wartosc: str) -> ZasadaKursu:
    match wartosc:
        case "nbp":
            return ZasadaKursu.NBP
        case "ebc":
            return ZasadaKursu.EBC
        case "podatek_dochodowy":
            return ZasadaKursu.PODATEK_DOCHODOWY
        case _:
            raise ValueError(f"Nieznana zasada kursu w ustawieniu: {wartosc}.")
