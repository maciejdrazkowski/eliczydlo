"""Dane różnicy kursowej i sprzedaży składnika w ewidencji ryczałtu: formularze obu operacji.

Kwoty są w złotych w `Decimal`, kursy są w złotych za jednostkę waluty. Rodzaj różnicy i źródło kursu są z `pit`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_waluty import RodzajRoznicy, ZrodloKursu
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika


@dataclass(frozen=True, slots=True)
class DodajRoznice:
    dzien: date
    numer_dowodu: str
    rodzaj: RodzajRoznicy
    waluta: str
    kwota_wal: Decimal
    kurs_poczatkowy: Decimal
    data_kursu_poczatkowego: date
    zrodlo_kursu_poczatkowego: ZrodloKursu
    tabela_poczatkowa: str | None
    kurs_zaplaty: Decimal
    data_kursu_zaplaty: date
    zrodlo_kursu_zaplaty: ZrodloKursu
    tabela_zaplaty: str | None
    sredni_nbp_zaplaty: Decimal | None
    punkt: Punkt
    powiazany: bool | None
    punkt_reszty: Punkt | None


@dataclass(frozen=True, slots=True)
class DodajZbycie:
    dzien: date
    numer_dowodu: str
    rodzaj: RodzajSkladnika
    grupa: GrupaSkladnika
    # Cena sprzedaży z dowodu. Z VAT, gdy firma jest czynna, przychód to kwota bez VAT należnego.
    kwota: Decimal
    vat_nalezny: Decimal | None
    wartosc_poczatkowa: Decimal | None
    wycofano: date | None
    nabyto: date | None
    bez_kontrahenta: bool | None
    kontrahent_kraj: str | None
    kontrahent_numer: str | None
    nr_ksef: str | None
    # Faktura, z której powstało zbycie. `None` znaczy wpis ręczny.
    faktura_sprzedazy_id: int | None = None
