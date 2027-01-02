"""Dane wpisu KPiR: kolumny, rodzaje, polecenia i wyniki. Bez SQL, reguł i odmów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum, auto


class KolumnaKpir(StrEnum):
    SPRZEDAZ = auto()
    POZOSTALE_PRZYCHODY = auto()
    ZAKUP_TOWAROW = auto()
    KOSZTY_UBOCZNE = auto()
    WYNAGRODZENIA = auto()
    POZOSTALE_WYDATKI = auto()
    INNE = auto()
    BADANIA_ROZWOJ = auto()


class RodzajZapisu(StrEnum):
    PIERWOTNY = auto()
    STORNO = auto()
    POPRAWKA = auto()


class OznaczenieWpisu(StrEnum):
    ZWYKLY = auto()
    ZBYCIE_SKLADNIKA = auto()
    SKLADKI_SPOLECZNE_WLASCICIELA = auto()
    SKLADKA_ZDROWOTNA_WLASCICIELA = auto()


class RodzajDowodu(StrEnum):
    FAKTURA = auto()
    RAPORT_FISKALNY = auto()
    DOWOD_WEWNETRZNY = auto()
    OPIS_DOSTAWY = auto()
    ZMNIEJSZENIE_22P = auto()
    INNY = auto()


class ZrodloWpisu(StrEnum):
    # zrodlo_id: przy RECZNY brak, przy pozostałych id dokumentu albo zdarzenia z opisu wartości
    RECZNY = auto()
    FAKTURA_SPRZEDAZY = auto()
    FAKTURA_ZAKUPU = auto()
    ZAPLATA_SPRZEDAZY = auto()
    ZAPLATA_ZAKUPU = auto()
    SKLADNIK_JEDNORAZOWY = auto()
    # zrodlo_id = id dokumentu VAT
    RAPORT_KASY = auto()
    RAPORT_KASY_MIESIECZNY = auto()
    # zrodlo_id = obliczenie_zapisane.id
    KILOMETROWKA_PRACOWNIKA = auto()
    VAT_OD_BRUTTO = auto()
    ODPIS = auto()
    ZBYCIE_PRZYCHOD = auto()
    ZBYCIE_KOSZT = auto()
    KOREKTA_WPLATY = auto()
    WPLATA_NA_SRODEK = auto()
    ZMNIEJSZENIE_KOSZTU = auto()
    ROZNICA_KURSOWA = auto()
    SPIS = auto()
    ZMNIEJSZENIE_22P = auto()
    UTRATA_ZWOLNIENIA_VAT = auto()
    KOREKTA_VAT = auto()
    SKLADKI_WLASCICIELA = auto()
    # zrodlo_id = lista_plac.id
    LISTA_PLAC_PRACOWNICY = auto()
    SKLADKI_PLATNIKA_PRACOWNICY = auto()
    PPK_PRACODAWCY = auto()
    # zrodlo_id = lista_plac_pozycja.id
    LISTA_PLAC_UMOWY = auto()
    SKLADKI_PLATNIKA_UMOWY = auto()
    # zrodlo_id = zlozenie.id
    WYNAGRODZENIE_PLATNIKA = auto()


@dataclass(frozen=True, slots=True)
class KwotaWpisu:
    """Kwota w kolumnie KPiR ze znakiem. Zmniejszenie jest ujemne (§ 6 ust. 2 pkt 2)."""

    kolumna: KolumnaKpir
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszWpis:
    # `data_ujecia` to dzień przychodu albo kosztu z reguły pit lub place (kol. 2).
    data_ujecia: date
    opis: str
    kwoty: tuple[KwotaWpisu, ...]
    numer_ksef: str | None
    numer_dowodu: str | None
    kontrahent_identyfikator: str | None
    kontrahent_nazwa: str | None
    kontrahent_adres: str | None
    # Część kolumny 14, której koszt jest już w innej kolumnie.
    w_tym_natura: Decimal | None
    opis_br: str | None
    uwagi: str | None
    oznaczenie: OznaczenieWpisu
    rodzaj_dowodu: RodzajDowodu
    zrodlo: ZrodloWpisu
    zrodlo_id: int | None
    kasowa: bool = False
    faktura_zakupu_id: int | None = None
    czesc: int = 1
    faktura_sprzedazy_id: int | None = None


@dataclass(frozen=True, slots=True)
class StornujWpis:
    wpis_id: int
    data_ujecia: date
    powod: str


@dataclass(frozen=True, slots=True)
class UzupelnijNumer:
    wpis_id: int
    numer_ksef: str | None
    numer_dowodu: str | None


@dataclass(frozen=True, slots=True)
class WynikWpisu:
    wpis_id: int
    rok: int
    lp: int


@dataclass(frozen=True, slots=True)
class WpisZrodla:
    id: int
    data_ujecia: date
    # Suma kwot wszystkich kolumn wpisu, ze znakiem.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PodgladStorna:
    """Potwierdzenie storna: opis, dzień i kwoty wpisu, który się odwraca."""

    opis: str
    dzien: str
    kwoty: str
