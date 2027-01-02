"""Dane wpisu ręcznego KPiR: polecenia zapisu, odjęcia VAT należnego i listy pracodawców. Bez SQL, reguł i odmów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, OznaczenieWpisu, RodzajDowodu
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class WpisReczny:
    data_ujecia: date
    opis: str
    kolumna: KolumnaKpir
    kwota: Decimal
    # Część kwoty w naturze, widoczna tylko przy wynagrodzeniach.
    w_tym_natura: Decimal | None
    oznaczenie: OznaczenieWpisu
    rodzaj_dowodu: RodzajDowodu
    kod_dowodu_wewnetrznego: str | None
    numer_ksef: str | None
    numer_dowodu: str | None
    kontrahent_identyfikator: str | None
    kontrahent_nazwa: str | None
    kontrahent_adres: str | None
    uwagi: str | None
    # Znaczy tylko przy przychodzie od pracodawcy z listy.
    potwierdzono_pracodawce: bool


@dataclass(frozen=True, slots=True)
class OdejmijVatNalezny:
    miesiac: Okres
    vat_nalezny: Decimal


@dataclass(frozen=True, slots=True)
class UstawPracodawcow:
    # Numery oddzielone przecinkami. Pusty napis znaczy, że lista jest podana i pusta.
    nipy: str
    od: date
