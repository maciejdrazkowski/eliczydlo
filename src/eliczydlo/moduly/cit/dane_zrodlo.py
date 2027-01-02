"""Podatek u źródła od wypłat spółki: tytuły, preferencje, dane reguły, rezydencja odbiorcy i polecenia operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

# Rodzaje wpisów w tabelach oświadczeń i kwot, nazwy z opisu N09-3-11 i N09-3-12 (N09-cit-3z4.md).
# Opinia o stosowaniu preferencji, art. 26 ust. 2g, i oświadczenie płatnika, art. 26 ust. 7a.
RODZAJ_OPINIA = "cit.opinia_preferencji"
RODZAJ_OSWIADCZENIE_PLATNIKA = "cit.zrodlo_oswiadczenie"
# Suma wypłacona poza programem przed początkiem ewidencji. Wpisywana raz na odbiorcę i rok podatkowy.
RODZAJ_WCZESNIEJ = "cit_zrodlo_wczesniej"


class TytulWyplaty(Enum):
    ODSETKI_I_LICENCJE = "odsetki_i_licencje"
    WIDOWISKA_I_SPORT = "widowiska_i_sport"
    USLUGI_NIEMATERIALNE = "uslugi_niematerialne"
    DYWIDENDA = "dywidenda"
    ZYSKI_KAPITALOWE_RAJ = "zyski_kapitalowe_raj"


# Próg 2 000 000 zł z art. 26 ust. 2e dotyczy odsetek, licencji i dywidend. Pozostałe tytuły są bez progu.
TYTULY_Z_PROGIEM: tuple[TytulWyplaty, ...] = (TytulWyplaty.ODSETKI_I_LICENCJE, TytulWyplaty.DYWIDENDA)


class PodstawaPreferencji(Enum):
    BRAK = "brak"
    UMOWA = "umowa"
    ZWOLNIENIE = "zwolnienie"


@dataclass(frozen=True, slots=True)
class DaneWyplatyZrodlo:
    tytul: TytulWyplaty
    kwota: Decimal
    odbiorca_nierezydent: bool
    powiazany: bool | None
    # Ten sam odbiorca, rok podatkowy płatnika, tylko tytuły z progiem.
    wyplacono_wczesniej: Decimal
    rozpoczete_miesiace_roku: int
    preferencja: PodstawaPreferencji
    stawka_umowna: Decimal | None
    dzien_certyfikatu: date | None
    certyfikat_wazny_do: date | None
    zmiana_siedziby_od: date | None
    opinia_wazna: bool
    oswiadczenie_platnika: bool


@dataclass(frozen=True, slots=True)
class DaneCertyfikatu:
    dzien_certyfikatu: date | None
    certyfikat_wazny_do: date | None
    zmiana_siedziby_od: date | None


@dataclass(frozen=True, slots=True)
class RekordRezydencji:
    """Wiersz kartoteki rezydencji tak jak leży w bazie. Czy certyfikat obowiązuje, liczy reguła, nie ten wiersz."""

    kraj: str
    certyfikat_od: date | None
    certyfikat_do: date | None
    zmiana_siedziby_od: date | None


@dataclass(frozen=True, slots=True)
class RezydencjaOsoby:
    kraj: str
    certyfikat_od: date | None
    certyfikat_do: date | None
    certyfikat_uwzgledniany: bool


@dataclass(frozen=True, slots=True)
class WyplacZrodlo:
    kontrahent_id: int
    tytul: TytulWyplaty
    dzien: date
    waluta: str
    kwota: Decimal
    preferencja: PodstawaPreferencji
    stawka_umowna: Decimal | None
    wyplacono_poza_programem: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapisanaWyplata:
    id: int
    podstawa: Decimal
    podatek: Decimal
    do_wyplaty: Decimal
    termin: date


@dataclass(frozen=True, slots=True)
class StornujWyplate:
    wyplata_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnietaWyplata:
    wyplata_id: int
    cofniecie_id: int


@dataclass(frozen=True, slots=True)
class WyplatyZrodla:
    rok: int


@dataclass(frozen=True, slots=True)
class PozycjaWyplaty:
    id: int
    kontrahent_id: int
    tytul: TytulWyplaty
    dzien: date
    kwota: Decimal
    podatek: Decimal


@dataclass(frozen=True, slots=True)
class ListaWyplat:
    wiersze: tuple[PozycjaWyplaty, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszRezydencje:
    kontrahent_id: int | None
    osoba_id: int | None
    kraj: str
    certyfikat_od: date | None
    certyfikat_do: date | None
    zmiana_siedziby_od: date | None


@dataclass(frozen=True, slots=True)
class ZapisanaRezydencja:
    id: int
    kraj: str
