"""Dane firmy i zgłoszenia zmiany: polecenia, wyniki i typy, które czytają usługa, reguły i ekran."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie


class ZmianaDanych(Enum):
    NAZWISKO = auto()
    NAZWA_FIRMY = auto()
    OBYWATELSTWO = auto()
    ADRES = auto()
    KONTAKT = auto()
    PKD = auto()
    DATA_DZIALALNOSCI = auto()
    RACHUNEK_FIRMOWY = auto()
    KSIEGOWY = auto()
    MIEJSCE_KSIAG = auto()


@dataclass(frozen=True, slots=True)
class DaneZmiany:
    """Polecenie reguły zgłoszenia. Dzień zmiany to `na_dzien` wywołania."""

    zmiana: ZmianaDanych


@dataclass(frozen=True, slots=True)
class SprawdzZmiane:
    zmiana: ZmianaDanych
    dzien_zmiany: date


@dataclass(frozen=True, slots=True)
class WynikZmiany:
    gdzie: str
    termin: date | None
    po_terminie: bool | None
    zdanie: str
    uwagi: tuple[str, ...]
    obliczenie: Obliczenie | None


@dataclass(frozen=True, slots=True)
class DaneFirmy:
    nip: str
    regon: str | None
    krs: str | None
    nazwa: str
    data_rozpoczecia: date
    data_zakonczenia: date | None


@dataclass(frozen=True, slots=True)
class AdresFirmy:
    kraj: str
    wojewodztwo: str | None
    powiat: str | None
    gmina: str | None
    miejscowosc: str
    ulica: str | None
    nr_domu: str
    nr_lokalu: str | None
    kod_pocztowy: str


@dataclass(frozen=True, slots=True)
class DanePodatnika:
    nip: str
    nazwa: str
    osoba_fizyczna: bool
    imie: str | None
    nazwisko: str | None
    data_urodzenia: date | None
    email: str | None
    telefon: str | None
    adres: AdresFirmy | None


@dataclass(frozen=True, slots=True)
class UrzadFirmy:
    kod: str
    nazwa: str | None
    adres: str | None
    nip: str | None


@dataclass(frozen=True, slots=True)
class KodPkd:
    kod: str


@dataclass(frozen=True, slots=True)
class PkdFirmy:
    glowny: str
    pozostale: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZmienFirme:
    od: date
    nazwa: str
    regon: str | None
    krs: str | None
    email: str | None
    telefon: str | None
    pkd_glowny: str | None
    adres_kraj: str
    adres_wojewodztwo: str | None
    adres_powiat: str | None
    adres_gmina: str | None
    adres_miejscowosc: str
    adres_ulica: str | None
    adres_nr_domu: str
    adres_nr_lokalu: str | None
    adres_kod_pocztowy: str
    # Pusta tabela nie usuwa zapisanych kodów. Usunięcie wymaga `usun_pkd_pozostale`. Formularz pokazuje zapisane kody.
    pkd_pozostale: tuple[KodPkd, ...] = ()
    usun_pkd_pozostale: bool = False


@dataclass(frozen=True, slots=True)
class ZapisanaZmiana:
    """`id` to numer oświadczenia, które zapisało zmianę."""

    id: int
    zmiana: ZmianaDanych
    wynik: WynikZmiany


@dataclass(frozen=True, slots=True)
class WynikZmianyFirmy:
    od: date
    zmiany: tuple[ZapisanaZmiana, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SladZmiany:
    """Zapis zmiany w oświadczeniu: poprzednia i nowa wartość jako tekst ustawienia, gdzie i do kiedy zgłosić."""

    poprzednia: str
    nowa: str
    gdzie: str
    termin: date | None


@dataclass(frozen=True, slots=True)
class ZmienUrzad:
    od: date
    kod: str


@dataclass(frozen=True, slots=True)
class ZmienionyProfil:
    id: int
    od: date


class StatusRejestracji(Enum):
    CZYNNY = auto()
    ZWOLNIONY = auto()
    NIEZAREJESTROWANY = auto()


class Czestotliwosc(Enum):
    MIESIECZNA = auto()
    KWARTALNA = auto()


@dataclass(frozen=True, slots=True)
class ProfilVat:
    id: int
    status: StatusRejestracji
    czestotliwosc: Czestotliwosc | None
    metoda_kasowa: bool | None
    # Kolumna `podstawa` przyjmuje NULL, gdy nie zapisano źródła, więc typ to `str | None`.
    podstawa: str | None
    od: date
    do: date | None


class TrybZaliczekPit(Enum):
    MIESIECZNE = auto()
    KWARTALNE = auto()
    UPROSZCZONE = auto()


@dataclass(frozen=True, slots=True)
class PokazFirme:
    dzien: date


class RodzajProfilu(Enum):
    FORMA = auto()
    VAT = auto()
    URZAD = auto()
    PODATEK = auto()


@dataclass(frozen=True, slots=True)
class OknoProfilu:
    id: int
    rodzaj: RodzajProfilu
    nazwa: str
    okno: Okno
    obowiazuje: bool


@dataclass(frozen=True, slots=True)
class KartaFirmy:
    firma: DaneFirmy
    adres: str | None
    profile: tuple[OknoProfilu, ...]


# Kształt zapisu adresu i PKD w `ustawienie`. Zapis (usługa zmiany firmy, przeniesienie) i odczyt idą tymi funkcjami.


def adres_do_json(adres: AdresFirmy | None) -> str:
    if adres is None:
        return ""
    dane: dict[str, str | None] = {
        "kraj": adres.kraj,
        "wojewodztwo": adres.wojewodztwo,
        "powiat": adres.powiat,
        "gmina": adres.gmina,
        "miejscowosc": adres.miejscowosc,
        "ulica": adres.ulica,
        "nr_domu": adres.nr_domu,
        "nr_lokalu": adres.nr_lokalu,
        "kod_pocztowy": adres.kod_pocztowy,
    }
    return json.dumps(dane, ensure_ascii=False, sort_keys=True)


def adres_z_json(tekst: str | None) -> AdresFirmy | None:
    # Pusty zapis to brak adresu, tak jak zapisuje go `adres_do_json(None)`. Nie jest to błąd JSON.
    if tekst is None or not tekst.strip():
        return None
    dane: dict[str, str | None] = json.loads(tekst)
    return AdresFirmy(
        kraj=_wymagany_klucz(dane, "kraj"),
        wojewodztwo=dane.get("wojewodztwo"),
        powiat=dane.get("powiat"),
        gmina=dane.get("gmina"),
        miejscowosc=_wymagany_klucz(dane, "miejscowosc"),
        ulica=dane.get("ulica"),
        nr_domu=_wymagany_klucz(dane, "nr_domu"),
        nr_lokalu=dane.get("nr_lokalu"),
        kod_pocztowy=_wymagany_klucz(dane, "kod_pocztowy"),
    )


def _wymagany_klucz(dane: dict[str, str | None], klucz: str) -> str:
    wartosc = dane.get(klucz)
    if wartosc is None:
        raise ValueError(f"Adres firmy bez pola {klucz} to błąd danych.")
    return wartosc


def pkd_do_json(pkd: PkdFirmy | None) -> str:
    if pkd is None:
        return ""
    return json.dumps({"glowny": pkd.glowny, "pozostale": list(pkd.pozostale)}, ensure_ascii=False, sort_keys=True)


def pkd_z_json(tekst: str | None) -> PkdFirmy | None:
    # Pusty zapis to brak PKD, tak jak zapisuje go `pkd_do_json(None)`. Nie jest to błąd JSON.
    if tekst is None or not tekst.strip():
        return None
    dane: dict[str, object] = json.loads(tekst)
    glowny = dane.get("glowny")
    pozostale = dane.get("pozostale")
    if not isinstance(glowny, str) or not isinstance(pozostale, list):
        raise ValueError("Ustawienie PKD firmy ma zły kształt to błąd danych.")
    if not all(isinstance(kod, str) for kod in pozostale):
        raise ValueError("Ustawienie PKD firmy ma zły kształt to błąd danych.")
    return PkdFirmy(glowny=glowny, pozostale=tuple(str(kod) for kod in pozostale))
