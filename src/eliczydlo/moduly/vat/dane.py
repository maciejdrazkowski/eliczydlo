"""Dane reguł limitu zwolnienia z VAT: czynności z datami i wartościami oraz wartość do limitu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class RodzajCzynnosci(Enum):
    SPRZEDAZ_KRAJOWA = auto()
    SPRZEDAZ_DO_UE = auto()
    EKSPORT = auto()
    ZWOLNIONA_PRZEDMIOTOWO = auto()
    ZWOLNIONA_NIERUCHOMOSCI_FINANSE_UBEZPIECZENIA = auto()
    ZWOLNIONA_POMOCNICZA = auto()
    SRODEK_TRWALY = auto()
    ODLEGLOSC_POZA_KRAJEM = auto()
    IMPORT_NA_ODLEGLOSC_POZA_KRAJEM = auto()
    PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE = auto()


@dataclass(frozen=True, slots=True)
class Czynnosc:
    id: str
    dzien: date
    rodzaj: RodzajCzynnosci
    wartosc_bez_podatku: Decimal


@dataclass(frozen=True, slots=True)
class DaneLimitu:
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneRozpoczecia:
    pierwsza_czynnosc: date
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneDrugiegoRoku:
    pierwsza_czynnosc: date
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneWartosci:
    wartosc: Decimal
    powiazany_zaniza: bool
    wartosc_rynkowa: Decimal | None


class Wylaczenie(Enum):
    # Nazwy są kodami tabeli `vat.wylaczenia_zwolnienia`, bo reguła szuka wiersza po nazwie kodu.
    ZAL_12 = auto()
    AKCYZA = auto()
    BUDYNKI = auto()
    TERENY_BUDOWLANE = auto()
    NOWE_SRODKI_TRANSPORTU = auto()
    ODLEGLOSC_20_42 = auto()
    ODLEGLOSC_26 = auto()
    ODLEGLOSC_27 = auto()
    ODLEGLOSC_28 = auto()
    CZESCI_45 = auto()
    PRAWNICZE = auto()
    DORADZTWO = auto()
    JUBILERSKIE = auto()
    SCIAGANIE_DLUGOW = auto()


@dataclass(frozen=True, slots=True)
class CzynnoscWylaczona:
    id: str
    dzien: date
    do: date
    kod: Wylaczenie


@dataclass(frozen=True, slots=True)
class DaneWylaczen:
    # `None` znaczy, że na ten rok nie ma żadnej odpowiedzi o wyłączeniach.
    sprawdzono: bool | None
    czynnosci: tuple[CzynnoscWylaczona, ...]


class Przyczyna(Enum):
    LIMIT = auto()
    REZYGNACJA = auto()
    WYLACZENIE = auto()


@dataclass(frozen=True, slots=True)
class DanePowrotu:
    dzien_utraty: date
    przyczyna: Przyczyna
    # Suma sprzedaży roku utraty jest potrzebna tylko dla utraty w 2025 r.
    sprzedaz_roku_utraty: Decimal | None
    # `None` znaczy, że firma działała przed rokiem utraty.
    pierwsza_czynnosc: date | None


@dataclass(frozen=True, slots=True)
class ZapiszWylaczenie:
    kod: Wylaczenie | None
    od: date
    do: date | None


@dataclass(frozen=True, slots=True)
class ZapiszPrzyczyne:
    dzien: date
    przyczyna: Przyczyna


@dataclass(frozen=True, slots=True)
class Zapisane:
    id: int


class RodzajSprzedazy(Enum):
    OGOLNA = auto()
    BUDOWLANA_DLA_PODATNIKA = auto()
    INNY_MOMENT = auto()


class PodstawaZwolnienia(Enum):
    ART_113 = auto()
    ART_43 = auto()
    ROZPORZADZENIE = auto()


@dataclass(frozen=True, slots=True)
class DaneMomentu:
    rodzaj: RodzajSprzedazy
    wykonanie: date | None
    faktura: date | None
    zaliczka: Decimal | None
    dzien_zaliczki: date | None


@dataclass(frozen=True, slots=True)
class DaneAdnotacji:
    metoda_kasowa: bool
    zwolnienie: PodstawaZwolnienia | None
    przepis: str | None
    nabywca_z_numerem_ex: bool
    numer_ex: str | None


class RodzajZakupu(Enum):
    SRODEK_RUCHOMY = auto()
    NIERUCHOMOSC = auto()
    POZOSTALE_UZYWANE = auto()
    TOWAR_LUB_MATERIAL = auto()


class Kierunek(Enum):
    NABYCIE_PRAWA = auto()
    UTRATA_PRAWA = auto()


class KierunekZmianyVat(Enum):
    ZMNIEJSZENIE = auto()
    ZWIEKSZENIE = auto()


@dataclass(frozen=True, slots=True)
class DaneOdliczenia:
    obowiazek_u_sprzedawcy: date
    otrzymanie: date
    zaplata_kasowa: date | None
    zwiazek_z_opodatkowana: bool
    odliczenie_dozwolone: bool | None


@dataclass(frozen=True, slots=True)
class DaneKorekty:
    rodzaj: RodzajZakupu
    kierunek: Kierunek
    podatek: Decimal
    odliczono_przy_zakupie: bool | None
    wartosc_poczatkowa: Decimal | None
    rok_oddania: Decimal | None
    rok_pierwszej_korekty: Decimal
    proporcja_roku_zmiany: Decimal | None
    koniec_okresu_oddania: date | None
    niewykorzystany: bool | None
    jednorazowo: bool


@dataclass(frozen=True, slots=True)
class FakturaPoUtracie:
    id: str
    kolejnosc: Decimal
    zwolniona: bool


@dataclass(frozen=True, slots=True)
class DaneFaktur:
    kolejnosc_utraty: Decimal
    faktury: tuple[FakturaPoUtracie, ...]


@dataclass(frozen=True, slots=True)
class DaneKorektyZakupu:
    kierunek: KierunekZmianyVat
    wystawiono: date
    otrzymano: date
    warunki_uzgodniono: date | None
    warunki_spelniono: date | None
    dzien_przyczyny: date | None
    prawo_do_odliczenia: bool | None
    odliczono_oryginal: bool | None


class ZdarzenieVatR(Enum):
    PIERWSZA_SPRZEDAZ_OPODATKOWANA = auto()
    UTRATA_ZWOLNIENIA = auto()
    REZYGNACJA = auto()
    REZYGNACJA_OD_PIERWSZEJ = auto()
    DOBROWOLNIE_ZWOLNIONY = auto()
    ZAMIAR_SME = auto()


class RodzajZgloszenia(Enum):
    VAT_R = "VAT-R"
    VAT_Z = "VAT-Z"


@dataclass(frozen=True, slots=True)
class DaneVatR:
    zdarzenie: ZdarzenieVatR
    zarejestrowany: bool


@dataclass(frozen=True, slots=True)
class DaneZmiany:
    zarejestrowany: bool
    tylko_dane_z_nip: bool | None
    zmiana_urzedu: bool | None


@dataclass(frozen=True, slots=True)
class SprawdzVatR:
    zdarzenie: ZdarzenieVatR
    dzien: date


@dataclass(frozen=True, slots=True)
class SprawdzZmianeDanych:
    dzien: date
    tylko_dane_z_nip: bool | None
    zmiana_urzedu: bool | None


@dataclass(frozen=True, slots=True)
class ZapiszZdarzenie:
    zdarzenie: ZdarzenieVatR
    dzien: date


@dataclass(frozen=True, slots=True)
class ZmianaStatusu:
    status: StatusRejestracji
    od: date
    czestotliwosc: Czestotliwosc | None
    podstawa: str


@dataclass(frozen=True, slots=True)
class WynikStatusu:
    profil_id: int
    status: StatusRejestracji
    od: date


@dataclass(frozen=True, slots=True)
class OdnotujZgloszenie:
    rodzaj: RodzajZgloszenia
    dzien: date
    zdarzenie_id: int | None
    sposob: str


@dataclass(frozen=True, slots=True)
class PokazLimit:
    rok: int


@dataclass(frozen=True, slots=True)
class SprzedazMiesiaca:
    okres: Okres
    wartosc: Decimal


@dataclass(frozen=True, slots=True)
class StanLimitu:
    rok: int
    obliczenie: Obliczenie
    zwolnienie: bool
    dzien_utraty: date | None
    czynnosc: Czynnosc | None
    wartosc_sprzedazy: Decimal | None
    limit: Decimal
    miesiace: tuple[SprzedazMiesiaca, ...]
    wylaczenia_sprawdzone: bool
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CzynnosciRoku:
    rok: int
    czynnosci: tuple[Czynnosc, ...]
    # Identyfikatory czynności z dni, w których firma była czynna.
    czynne: tuple[str, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SprzedazBezFaktur:
    dzien: date
    rodzaj: RodzajCzynnosci
    kwota: Decimal
    powiazany_zaniza: bool
    wartosc_rynkowa: Decimal | None


@dataclass(frozen=True, slots=True)
class SprzedazRoku:
    rok: int
    # Suma od 1 stycznia do tego dnia. `None` znaczy 31 grudnia.
    do: date | None
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PierwszaCzynnosc:
    # `None` znaczy, że firma sprzedawała już wcześniej, niż program zna początek roku.
    dzien: date | None


@dataclass(frozen=True, slots=True)
class OznaczSprzedaz:
    # `faktura:<id>` albo `wpis:<id>:<pole>`.
    zrodlo: str
    rodzaj: RodzajCzynnosci


@dataclass(frozen=True, slots=True)
class CofnijOznaczenie:
    oznaczenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazPowrot:
    dzien: date


@dataclass(frozen=True, slots=True)
class StanPowrotu:
    czekanie: Obliczenie
    wylaczenie: Obliczenie
    uwagi: tuple[str, ...]


class RodzajMalego(Enum):
    # Sprzedaż to limit 2 000 000 euro, prowizje pośrednika i zarządzającego to limit 45 000 euro (art. 2 pkt 25).
    SPRZEDAZ = auto()
    PROWIZJE = auto()


@dataclass(frozen=True, slots=True)
class DaneMalego:
    rodzaj: RodzajMalego
    wartosc_z_podatkiem: Decimal
    # `None` znaczy, że kursu euro nie ma, a reguła odmawia przed przeliczeniem limitu.
    kurs: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneWyboruKasowej:
    maly_podatnik: bool
    rozliczenie_kwartalne: bool


@dataclass(frozen=True, slots=True)
class Wplata:
    id: str
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneKasowe:
    wydanie: date
    # `None` znaczy, że status nabywcy nie był sprawdzony na dzień wydania, a wynik z innego dnia się nie bierze.
    nabywca_czynny: bool | None
    brutto: Decimal
    wplaty: tuple[Wplata, ...]


@dataclass(frozen=True, slots=True)
class DaneRezygnacji:
    stosowana_od: date


@dataclass(frozen=True, slots=True)
class Sprzedaz:
    id: str
    dzien: date
    brutto: Decimal


@dataclass(frozen=True, slots=True)
class DaneUtraty:
    limit: Decimal
    sprzedaz: tuple[Sprzedaz, ...]


@dataclass(frozen=True, slots=True)
class SprawdzMalego:
    rok: int
    rodzaj: RodzajMalego


@dataclass(frozen=True, slots=True)
class SprawdzKasowa:
    wydanie: date
    nabywca_nip: str | None
    brutto: Decimal
    wplaty: tuple[Wplata, ...]
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapiszSprzedazBrutto:
    rok: int
    rodzaj: RodzajMalego
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class UstawMetode:
    stosowana: bool
    od: date


@dataclass(frozen=True, slots=True)
class PodgladMetody:
    stosowana: bool
    od: date
    zawiadomienie_do: date
    po_terminie: bool


@dataclass(frozen=True, slots=True)
class WynikMetody:
    profil_id: int
    stosowana: bool
    od: date
    zawiadomienie_do: date


@dataclass(frozen=True, slots=True)
class SprawdzUtrate:
    rok: int


class PoziomLimitu(Enum):
    BRAK = auto()
    OSTRZEZENIE = auto()
    ALARM = auto()
    UTRATA = auto()


@dataclass(frozen=True, slots=True)
class LimitZPoziomem:
    stan: StanLimitu
    poziom: PoziomLimitu
