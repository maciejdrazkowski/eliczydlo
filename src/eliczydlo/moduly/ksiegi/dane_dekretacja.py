"""Dane dokumentów do dekretacji: sprzedaż, zaliczki i listy płac, z wynikiem dekretacji (krok N08-1-15).

Kwoty w `Decimal` w złotych, ze znakiem. Korekta ma kwoty ujemne po tych samych stronach co dokument pierwotny,
a jeden znak obowiązuje w całym poleceniu. Daty jako `date`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ksiegi.dane_dekret import KursDekretu


class PrawoOdliczenia(Enum):
    PELNE = auto()
    CZESCIOWE = auto()
    BRAK = auto()


@dataclass(frozen=True, slots=True)
class KwotaKonta:
    """Kwota na koncie przychodu albo środków, w złotych, ze znakiem."""

    konto: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DekretSprzedazy:
    faktura_id: int
    dokument_id: int | None
    numer: str
    data_operacji: date
    data_ujecia: date
    data_dowodu: date
    opis: str
    osoba_odpowiedzialna: str
    kontrahent_id: int
    termin: date | None
    przychody: tuple[KwotaKonta, ...]
    vat: Decimal
    brutto_waluty: Decimal | None
    kurs: KursDekretu | None
    # Faktury ZAL rozliczane tą fakturą.
    zaliczki: tuple[int, ...] = ()
    # Faktura korygowana. Korekta ma kwoty ujemne albo dodatnie, nigdy razem.
    koryguje_faktura_id: int | None = None


@dataclass(frozen=True, slots=True)
class DekretZaliczki:
    faktura_id: int
    dokument_id: int | None
    numer: str
    data_operacji: date
    data_ujecia: date
    data_dowodu: date
    opis: str
    osoba_odpowiedzialna: str
    kontrahent_id: int
    brutto: Decimal
    vat: Decimal
    # Konta 100, 130, 131 z polecenia. Pusta krotka znaczy, że wpłata przyjdzie z wyciągu.
    konta_srodkow: tuple[KwotaKonta, ...]


@dataclass(frozen=True, slots=True)
class WynikDekretacji:
    # None = nic nie powstało, bo wpłata przyjdzie z wyciągu.
    dekret_id: int | None
    # None = dekret nie otwiera rozrachunku.
    rozrachunek_id: int | None
    # Dekrety pomocnicze: wpłaty zaliczki i rozliczenia zaliczek.
    pomocnicze: tuple[int, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DekretListyPlac:
    lista_plac_id: int
    dzien: date
    osoba_odpowiedzialna: str
    brutto: Decimal
    skladki_ubezpieczonych: Decimal
    skladki_platnika: Decimal
    w_tym_emerytalne_platnika: Decimal
    zaliczka_pit: Decimal
    inne_potracenia: Decimal
    zasilki: Decimal
    ppk_pracodawcy: Decimal
