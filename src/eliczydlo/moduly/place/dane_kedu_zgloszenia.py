"""Dane zgłoszenia ZUA, ZZA albo ZWUA w formacie KEDU: osoba, tytuł, zakres ubezpieczeń i ustanie stosunku pracy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class RodzajZgloszenia(Enum):
    ZUA = "ZUA"
    ZZA = "ZZA"
    ZWUA = "ZWUA"


class PrzyczynaWyrejestrowania(Enum):
    # Kody przyczyny z formularza ZWUA; nazwy to opisy z wykazu ZUS.
    USTANIE_TYTULU = "100"
    ZGON = "500"
    INNA = "600"
    ZAWIESZENIE_DZIALALNOSCI = "700"
    ZAWIESZENIE_MARYNARZA = "750"
    PRZEJSCIE_ZAKLADU = "800"


class Inicjatywa(Enum):
    # Kto zaproponował rozwiązanie stosunku pracy; przy porozumieniu stron liczy się strona proponująca.
    PRACOWNIK = "1"
    PRACODAWCA = "2"


@dataclass(frozen=True, slots=True)
class AdresZgloszenia:
    kod_pocztowy: str
    miejscowosc: str
    gmina: str | None
    ulica: str | None
    numer_domu: str
    numer_lokalu: str | None
    telefon: str | None


@dataclass(frozen=True, slots=True)
class OsobaZgloszenia:
    pesel: str
    nazwisko: str
    imie: str
    data_urodzenia: date
    nazwisko_rodowe: str
    obywatelstwo: str
    plec: str
    kod_zawodu: str
    kod_nfz: str
    zameldowanie: AdresZgloszenia
    zamieszkanie: AdresZgloszenia | None
    korespondencja: AdresZgloszenia | None


@dataclass(frozen=True, slots=True)
class ZakresUbezpieczen:
    emerytalne: bool
    rentowe: bool
    chorobowe: bool
    wypadkowe: bool
    zdrowotne: bool
    dobrowolne_chorobowe_od: date | None


@dataclass(frozen=True, slots=True)
class UstanieStosunkuPracy:
    ostatni_dzien: date
    kod_trybu: str
    kod_podstawy: str
    podstawa_opis: str | None
    inicjatywa: Inicjatywa


@dataclass(frozen=True, slots=True)
class DaneZgloszeniaKedu:
    rodzaj: RodzajZgloszenia
    nip_platnika: str
    osoba: OsobaZgloszenia
    kod_tytulu: str  # 6 cyfr
    zdarzenie: date
    zakres: ZakresUbezpieczen | None
    przyczyna: PrzyczynaWyrejestrowania | None
    ustanie: UstanieStosunkuPracy | None


@dataclass(frozen=True, slots=True)
class PrzygotujZgloszenie:
    umowa_id: int
    rodzaj: RodzajZgloszenia
    przyczyna: PrzyczynaWyrejestrowania | None
    ustanie: UstanieStosunkuPracy | None


@dataclass(frozen=True, slots=True)
class DaneDoZus:
    osoba_id: int
    nazwisko_rodowe: str | None
    obywatelstwo: str | None
    kod_zawodu: str | None
    kod_nfz: str | None
    zameldowanie: AdresZgloszenia | None
    korespondencja: AdresZgloszenia | None
    brakuje: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszDaneDoZus:
    osoba_id: int
    nazwisko_rodowe: str
    obywatelstwo: str
    kod_zawodu: str
    kod_nfz: str
    zameldowanie: AdresZgloszenia
    korespondencja: AdresZgloszenia | None
