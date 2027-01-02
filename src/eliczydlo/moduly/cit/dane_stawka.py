"""Dane małego podatnika i stawki CIT: odpowiedzi o utworzeniu spółki i wkładach, dane wejściowe reguł i polecenie operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane import StatusCit, Temat
from eliczydlo.silnik.okres import Okres


class Utworzenie(Enum):
    ZWYKLE = "zwykle"
    PRZEKSZTALCENIE_POLACZENIE_PODZIAL = "przeksztalcenie_polaczenie_podzial"
    WKLAD_ZALOZYCIELI = "wklad_zalozycieli"
    MAJATEK_Z_LIKWIDACJI = "majatek_z_likwidacji"
    WKLAD_PO_UTWORZENIU = "wklad_po_utworzeniu"


class WkladDoInnego(Enum):
    BRAK = "brak"
    PODZIAL = "podzial"
    WKLAD = "wklad"
    MAJATEK_Z_LIKWIDACJI = "majatek_z_likwidacji"


@dataclass(frozen=True, slots=True)
class OdpowiedziStawka:
    # Przychód z VAT poprzedniego roku wpisuje użytkownik; `None` znaczy, że nie wpisano i program nie zgaduje.
    przychod_z_vat_poprzedni_rok: Decimal | None
    przychody_art_21_22: Decimal
    utworzenie: Utworzenie
    wklad_otrzymany: Decimal | None
    wklad_do_innego: WkladDoInnego
    wklad_wniesiony: Decimal | None


TEMAT_STAWKA: Temat[OdpowiedziStawka] = Temat(
    kod="stawka",
    typ=OdpowiedziStawka,
    kwoty=("przychod_z_vat_poprzedni_rok", "przychody_art_21_22", "wklad_otrzymany", "wklad_wniesiony"),
)


@dataclass(frozen=True, slots=True)
class DaneMalyPodatnik:
    przychod_z_vat_poprzedni_rok: Decimal
    kurs_euro: Decimal


@dataclass(frozen=True, slots=True)
class DaneStawka:
    rok: Okres
    status: StatusCit
    numer_roku: int
    przychody_roku: Decimal
    kurs_roku: Decimal
    utworzenie: Utworzenie
    wklad_otrzymany: Decimal | None
    kurs_wkladu_otrzymanego: Decimal | None
    wklad_do_innego: WkladDoInnego
    wklad_wniesiony: Decimal | None
    kurs_wkladu_wniesionego: Decimal | None


@dataclass(frozen=True, slots=True)
class OpiszStawke:
    rok: date
    przychod_z_vat_poprzedni_rok: Decimal | None
    przychody_art_21_22: Decimal
    utworzenie: Utworzenie
    wklad_otrzymany: Decimal | None
    wklad_do_innego: WkladDoInnego
    wklad_wniesiony: Decimal | None


@dataclass(frozen=True, slots=True)
class WynikStawki:
    zdanie: str
