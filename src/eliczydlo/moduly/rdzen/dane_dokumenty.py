"""Typy dokumentów rdzenia: kartoteka skanów, przypięcia do wpisów i wyszukiwanie wpisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.pliki import Plik


class CelDokumentu(Enum):
    FAKTURA_SPRZEDAZY = "faktura_sprzedazy"
    FAKTURA_ZAKUPU = "faktura_zakupu"
    WYCIAG = "wyciag_pozycja"
    SRODEK_TRWALY = "srodek_trwaly"
    WPLATA = "wplata"
    UMOWA = "umowa"


@dataclass(frozen=True, slots=True)
class SzukajWpisu:
    """Kryteria wyszukiwania. Wyniki są uszeregowane, a nie odfiltrowane: pierwsze są najbliższe podanym wartościom."""

    cel: CelDokumentu
    tekst: str | None
    kwota: Decimal | None
    dzien: date | None
    limit: int = 20


@dataclass(frozen=True, slots=True)
class TrafienieWpisu:
    """Wiersz dokumentu do wskazania w wpisie. `numer` jest pusty, gdy dokument nie ma jeszcze numeru."""

    cel: CelDokumentu
    wiersz_id: int
    numer: str
    opis: str
    dzien: date | None
    kwota: Decimal | None
    zaksiegowany: bool


class RodzajDokumentu(Enum):
    FAKTURA_SPRZEDAZY = "faktura_sprzedazy"
    FAKTURA_ZAKUPU = "faktura_zakupu"
    WYCIAG_BANKOWY = "wyciag_bankowy"
    UPO = "upo"
    INNY = "inny"


class ZrodloDokumentu(Enum):
    KSEF = "ksef"
    WYSTAWIENIE = "wystawienie"
    RECZNIE = "recznie"
    IMPORT = "import"


class CzescDokumentow(Enum):
    BEZ_DATY = "bez_daty"
    BEZ_WPISU = "bez_wpisu"
    PRZYPISANE = "przypisane"


@dataclass(frozen=True, slots=True)
class DodajDokument:
    """Nowy dokument z plikiem. `cel` i `wiersz_id` podaje się razem albo wcale."""

    plik: Plik
    rodzaj: RodzajDokumentu
    numer: str | None
    kontrahent_nip: str | None
    data_dokumentu: date | None
    kwota_brutto: Decimal | None
    cel: CelDokumentu | None
    wiersz_id: int | None


@dataclass(frozen=True, slots=True)
class UstawDateDokumentu:
    dokument_id: int
    data_dokumentu: date


@dataclass(frozen=True, slots=True)
class PrzypnijDokument:
    dokument_id: int
    cel: CelDokumentu
    wiersz_id: int


@dataclass(frozen=True, slots=True)
class OdepnijDokument:
    dokument_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WycofajDokument:
    dokument_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class Dokument:
    """Czynny dokument. `cel` jest pusty, gdy `tabela` nie jest wartością `CelDokumentu`, np. po przeniesieniu."""

    id: int
    rodzaj: RodzajDokumentu
    plik_id: int
    klucz_pliku: str
    nazwa_pliku: str
    numer_dokumentu: str | None
    nr_ksef: str | None
    kontrahent_nip: str | None
    data_dokumentu: date | None
    kwota_brutto: Decimal | None
    zrodlo: ZrodloDokumentu
    cel: CelDokumentu | None
    wiersz_id: int | None
    dodano: datetime


@dataclass(frozen=True, slots=True)
class PokazDokumenty:
    czesc: CzescDokumentow


@dataclass(frozen=True, slots=True)
class ListaDokumentow:
    wiersze: tuple[Dokument, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikDokumentu:
    id: int
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszTrafienia:
    """Wiersz wyszukiwania. Kolumny tabeli czytają atrybuty wiersza, więc pola trafienia są tu też właściwościami."""

    id: int
    trafienie: TrafienieWpisu

    @property
    def numer(self) -> str:
        return self.trafienie.numer

    @property
    def opis(self) -> str:
        return self.trafienie.opis

    @property
    def dzien(self) -> date | None:
        return self.trafienie.dzien

    @property
    def kwota(self) -> Decimal | None:
        return self.trafienie.kwota

    @property
    def zaksiegowany(self) -> bool:
        return self.trafienie.zaksiegowany


@dataclass(frozen=True, slots=True)
class ListaTrafien:
    wiersze: tuple[WierszTrafienia, ...]
    uwagi: tuple[str, ...]
