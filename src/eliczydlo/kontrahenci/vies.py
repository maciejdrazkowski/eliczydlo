"""VIES (`ec.europa.eu`), potwierdzenie rejestracji VAT UE kontrahenta.

Zwolnienie wewnątrzwspólnotowej dostawy towarów (art. 42 ust. 1 pkt 3
ustawy o VAT) wymaga potwierdzenia, że nabywca jest zarejestrowanym
podatnikiem VAT UE. Potwierdzeniem jest odpowiedź systemu VIES; jeśli
system ją nadał, w wyniku jest numer referencyjny zapytania
(`numer_referencyjny`) i to on, nie ekran, jest dowodem sprawdzenia —
wynik zapisuje się do dziennika zdarzeń (`uslugi.kontrahenci.sprawdz_vies`).

To pytanie o REJESTRACJĘ VAT UE, inne niż pytanie białej listy
(krajowy status VAT) i niż GUS (nazwa, adres, REGON): kontrahent może
mieć status VAT „Czynny” i jednocześnie nie być zarejestrowany do
transakcji unijnych, i odwrotnie. Błąd sieci NIE jest odpowiedzią
odmowną: `wazny` ma trzy stany (True, False, None przy błędzie), jak
`WynikRachunku.przypisany` na białej liście.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from xml.sax.saxutils import escape

import httpx

from eliczydlo.bledy import NieprawidloweDaneError

_BASE_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api"
_HTTP_TIMEOUT_S = 15.0

#: Rozpoznane odpowiedzi VIES o numerze: dwie definitywne i próg między
#: „numeru nie ma” a „nie udało się zapytać”. Wszystko poza nimi
#: (limity zapytań, niedostępna usługa, timeout) trafia do `blad`.
_UZYTKOWNIK_WAZNY = "VALID"
_UZYTKOWNIK_NIEUZNANY = "INVALID"

#: Państwa członkowskie akceptowane w kodzie VAT — kody VIES, nie ISO:
#: Grecja to EL (nie GR), a Irlandia Północna po brexicie to XI. Lista
#: jest zamknięta, żeby literówka typu „POL123456” nie uciekła do VIES
#: jako państwo „PO”.
PANSTWA = (
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES",
    "FI", "FR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT",
    "NL", "PL", "PT", "RO", "SE", "SI", "SK", "XI",
)

_ZNAKI_ODSZUMACZAJACE = re.compile(r"[\s./\-]")
_KOD_VAT = re.compile(r"^([A-Z]{2})([A-Z0-9]+)$")


@dataclass(frozen=True)
class WynikVies:
    """Odpowiedź VIES o numerze VAT UE.

    `wazny` ma trzy stany: `True` — zarejestrowany, `False` — nie jest
    zarejestrowany, `None` — nie udało się zapytać (`blad` ustawiony).
    Trzeci stan istnieje po to, żeby awarii nie dało się pomylić z
    odmową: pierwsza wymaga ponowienia, druga — decyzji o zwolnieniu."""

    kod_panstwa: str
    vat: str
    wazny: bool | None
    nazwa: str | None = None
    adres: str | None = None
    #: Numer referencyjny zapytania z VIES. `""` albo `None`, gdy VIES go
    #: nie nadał; wtedy dowodem sprawdzenia zostaje wpis w dzienniku
    #: zdarzeń z datą i odpowiedzią.
    numer_referencyjny: str | None = None
    data_sprawdzenia: str | None = None
    blad: str | None = None

    @property
    def kod_vat(self) -> str:
        return f"{self.kod_panstwa}{self.vat}"

    @property
    def komunikat(self) -> str:
        if self.blad:
            return (
                f"NIE UDAŁO SIĘ sprawdzić {self.kod_vat} w VIES: {self.blad}\n"
                "Brak potwierdzenia rejestracji VAT UE nie pozwala zastosować "
                "zwolnienia z art. 42 ust. 1 pkt 3 ustawy o VAT. Ponów "
                "sprawdzenie przed wystawieniem faktury."
            )
        if self.wazny:
            dowod = (
                f"Numer referencyjny zapytania: {self.numer_referencyjny}"
                if self.numer_referencyjny
                else "Numer referencyjny: VIES nie nadał (dowód sprawdzenia: wpis w dzienniku zdarzeń)"
            )
            return (
                f"{self.kod_vat} jest zarejestrowany jako podatnik VAT UE na dzień "
                f"{self.data_sprawdzenia}. {dowod}"
            )
        return (
            f"{self.kod_vat} NIE jest zarejestrowany jako podatnik VAT UE "
            f"(odpowiedź VIES na dzień {self.data_sprawdzenia}). "
            "Brak podstawy do zwolnienia z art. 42 ust. 1 pkt 3 ustawy o VAT."
        )


def rozloz_kod_vat(tekst: str) -> tuple[str, str]:
    """Rozkłada `PL1234567890`, `pl 123-456-7890` i same cyfry (wtedy
    Polska) na (państwo, numer). Cokolwiek innego to zły napis, nie
    zapytanie o nic."""
    zbereznialy = _ZNAKI_ODSZUMACZAJACE.sub("", tekst).upper()
    if not zbereznialy:
        raise NieprawidloweDaneError(
            "Podaj kod VAT UE, np. PL1234567890 albo DE123456789.", kod="kontrahenci.vies_pusty_kod"
        )
    dopasowanie = _KOD_VAT.match(zbereznialy)
    if dopasowanie is None:
        if zbereznialy.isdigit():
            return "PL", zbereznialy
        raise NieprawidloweDaneError(
            f"{tekst!r} nie jest kodem VAT UE — zacznij od państwa (np. PL, DE, CZ) i numeru.",
            kod="kontrahenci.vies_zly_kod",
        )
    panstwo, numer = dopasowanie.groups()
    if panstwo not in PANSTWA:
        raise NieprawidloweDaneError(
            f"{panstwo!r} nie jest państwem członkowskim UE (północna Irlandia to XI).",
            kod="kontrahenci.vies_zle_panstwo",
        )
    return panstwo, numer


def sprawdz(kod_vat: str, *, client: httpx.Client | None = None) -> WynikVies:
    """Pyta VIES o numer VAT UE. Nigdy nie rzuca wyjątku z powodu błędu
    sieci albo usługi — zwraca wynik z `blad`, jak biała lista. Zły
    kod (`NieprawidloweDaneError`) wychodzi PRZED zapytaniem."""
    panstwo, numer = rozloz_kod_vat(kod_vat)

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        # Ścieżka REST VIES: `/ms/{państwo}/vat/{numer}` — segment `vat`
        # jest częścią kontraktu, jego brak daje 404 brzegu, nie odpowiedź.
        odpowiedz = http.get(f"{_BASE_URL}/ms/{panstwo}/vat/{numer}")
        odpowiedz.raise_for_status()
        dane = odpowiedz.json()
    except (httpx.HTTPError, ValueError) as exc:
        return WynikVies(kod_panstwa=panstwo, vat=numer, wazny=None, blad=str(exc))
    finally:
        if wlasny_klient:
            http.close()

    if not isinstance(dane, dict):
        return WynikVies(kod_panstwa=panstwo, vat=numer, wazny=None, blad="odpowiedź VIES bez treści JSON")

    blad_uslugi = dane.get("error")
    if blad_uslugi:
        return WynikVies(
            kod_panstwa=panstwo,
            vat=numer,
            wazny=None,
            blad=f"VIES: {blad_uslugi}" if isinstance(blad_uslugi, str) else f"VIES: {blad_uslugi!r}",
        )

    status = dane.get("userError")
    if status == _UZYTKOWNIK_WAZNY:
        wazny: bool | None = True
    elif status == _UZYTKOWNIK_NIEUZNANY:
        wazny = False
    else:
        return WynikVies(
            kod_panstwa=panstwo,
            vat=numer,
            wazny=None,
            blad=f"VIES nie dał odpowiedzi o numerze (status {status or 'pusty'})",
        )

    return WynikVies(
        kod_panstwa=panstwo,
        vat=dane.get("vatNumber") or numer,
        wazny=wazny,
        nazwa=(dane.get("name") or None) if wazny else None,
        adres=(dane.get("address") or None) if wazny else None,
        numer_referencyjny=dane.get("requestIdentifier") or None,
        data_sprawdzenia=(dane.get("requestDate") or "").split("T")[0] or None,
    )
