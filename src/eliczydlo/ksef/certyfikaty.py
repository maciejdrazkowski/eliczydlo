"""Wnioski o certyfikaty KSeF 2.0 przez API: typ Authentication i typ Offline.

Cel: wejście do KSeF bez gotowego pliku `.p12` z aplikacji web. Po
uwierzytelnieniu podpisem XAdES program pobiera dane DN podmiotu
(`/certificates/enrollments/data`), buduje CSR (PKCS#10, DER), składa wniosek
(`/certificates/enrollments`), czeka na wystawienie, pobiera certyfikat
(`/certificates/retrieve`) i zapisuje go razem z kluczem do katalogu sekretów:
`ksef-{srodowisko}.p12` (Authentication, czytany przez `ksef.auth`) albo
`ksef-offline-{srodowisko}.p12` (Offline, podpis KOD II przy fakturach
offline24).

Granice wynikające z dokumentacji MF (`CIRFMF/ksef-api`, `certyfikaty-KSeF.md`):

- wniosek idzie wyłącznie po uwierzytelnieniu podpisem XAdES — token KSeF
  nie pozwala złożyć wniosku;
- DN w CSR musi być identyczny z danymi z `/certificates/enrollments/data`
  (pochodzą z certyfikatu użytego do uwierzytelnienia); jakakolwiek zmiana
  oznacza odrzucenie wniosku;
- przez API nie ma logowania Profilem Zaufanym, więc PIERWSZY certyfikat
  podmiotu wymaga certyfikatu do podpisu z innego źródła (kwalifikowany,
  pieczęć firmowa albo certyfikat z aplikacji web). Kolejne wnioski już
  chodzą z certyfikatu wewnętrznego KSeF;
- kolejność i kodowanie atrybutów DN (kolejność RDN, UTF8String albo
  PrintableString) według wzorca MF — `CryptographyService
  .CreateSubjectDistinguishedName` w ksef-client-csharp (MIT); zmiana
  kolejności grozi odrzuceniem przez porównanieDN.
"""

from __future__ import annotations

import base64
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.asymmetric.ec import (
    SECP256R1,
    EllipticCurvePrivateKey,
    generate_private_key,
)
from cryptography.x509.oid import NameOID, ObjectIdentifier

from eliczydlo.bledy import KsefError
from eliczydlo.core import sekrety
from eliczydlo.core.pliki import zapisz_atomowo
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksef import ponawianie
from eliczydlo.ksef.auth import SesjaKSeF, uwierzytelnij

#: Nazwy niskimi literami dla CLI i komunikatów; wartości API w wyliczeniu
#: `KsefCertificateType` (OpenAPI 2.0) to `Authentication` i `Offline`.
TYPY = ("authentication", "offline")
#: Polskie napisy typów certyfikatu dla okna i strony. Wartość z `TYPY` idzie do wniosku bez zmian.
ETYKIETY_TYPU: dict[str, str] = {
    "authentication": "Authentication (certyfikat do logowania)",
    "offline": "Offline (podpis KOD II przy fakturach offline24)",
}

#: Środowiska, na które wolno składać wniosek. Produkcja wymaga osobnej
#: decyzji o pierwszej autoryzacji produkcyjnej (patrz `ksef.auth
#: ._pozyskaj_certyfikat`), a ta faza obejmuje środowiska test i demo.
SRODOWISKA_WNIOSKU = ("test", "demo")

_HTTP_TIMEOUT_S = 60.0

#: Polling statusu wniosku: wystawianie jest asynchroniczne, ale wniosek
#: zwykle jest gotowy po chwili; limit jest na wypadek wiszącego
#: środowiska, nie na normalny przypadek.
POLL_PROBY = 90
POLL_ODSTEP_S = 2.0

#: Wzór pola `certificateName` z OpenAPI (długość 5-100 sprawdza osobno
#: walidacja przed złożeniem wniosku).
_WZOR_NAZWY = re.compile(r"^[a-zA-Z0-9_\- ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]+$")

#: OID `uniqueIdentifier` (2.5.4.45) — nie ma go w `NameOID` biblioteki.
_OID_UNIKALNY_IDENTYFIKATOR = ObjectIdentifier("2.5.4.45")


@dataclass(frozen=True)
class WniosekZlozony:
    numer_referencyjny: str
    zlozono: str


@dataclass(frozen=True)
class StatusWniosku:
    kod: int
    opis: str
    szczegoly: tuple[str, ...] = ()
    numer_seryjny: str | None = None


@dataclass(frozen=True)
class CertyfikatPobrany:
    """Treść certyfikatu (DER) i jego nazwa własna z metadanych. Nazwa
    zasila wynik przy kontynuacji przerwanego wniosku, której wołający
    nie pamięta (`--referencja` bez `--nazwa`)."""

    der: bytes
    nazwa_wlasna: str


@dataclass(frozen=True)
class DaneWniosku:
    """Dane DN z `/certificates/enrollments/data` — jedyne wartości, które
    wolno wpisać do CSR.

    `imiona` to lista, bo dokumentacja MF mówi wprost, że `givenName`
    może wrócić wielokrotnie. Pole `None` znaczy „atrybutu nie było w
    odpowiedzi" i do CSR nie trafia."""

    nazwa_powszechna: str
    kraj: str
    nazwisko: str | None = None
    imiona: tuple[str, ...] = ()
    nazwa_organizacji: str | None = None
    jednostka_organizacyjna: str | None = None
    identyfikator_organizacji: str | None = None
    numer_seryjny_podmiotu: str | None = None
    unikalny_identyfikator: str | None = None

    @classmethod
    def z_odpowiedzi(cls, dane: dict) -> DaneWniosku:
        nazwa = dane.get("commonName")
        kraj = dane.get("countryName")
        if not nazwa or not kraj:
            raise KsefError(
                "/certificates/enrollments/data nie zwrócił commonName albo "
                "countryName — bez tych pól wniosek nie może zostać złożony. "
                f"Odpowiedź: {dane}",
                kod="ksef.certyfikat_dane_niekompletne",
            )
        imiona = dane.get("givenName")
        if imiona is None:
            imiona_tuple: tuple[str, ...] = ()
        elif isinstance(imiona, str):
            imiona_tuple = (imiona,)
        else:
            imiona_tuple = tuple(str(w) for w in imiona)
        return cls(
            nazwa_powszechna=str(nazwa),
            kraj=str(kraj),
            nazwisko=dane.get("surname"),
            imiona=imiona_tuple,
            nazwa_organizacji=dane.get("organizationName"),
            jednostka_organizacyjna=dane.get("organizationalUnitName"),
            identyfikator_organizacji=dane.get("organizationIdentifier"),
            numer_seryjny_podmiotu=dane.get("serialNumber"),
            unikalny_identyfikator=dane.get("uniqueIdentifier"),
        )


def _wartosc_api(typ: str) -> str:
    """Nazwa typu certyfikatu używana przez API KSeF."""
    if typ == "authentication":
        return "Authentication"
    if typ == "offline":
        return "Offline"
    raise KsefError(
        f"Nieznany typ certyfikatu: {typ!r} — dozwolone: {', '.join(TYPY)}.",
        kod="ksef.certyfikat_typ_nieznany",
    )


def nazwa_pliku_p12(srodowisko: str, typ: str) -> str:
    """Nazwa pliku sekretu, w który zapisujemy parę certyfikat+klucz.

    Authentication zastępuje plik wymagany dziś przez `ksef.auth`
    (`ksef-{srodowisko}.p12`), Offline dostaje osobną nazwę, bo certyfikat
    offline NIE uwierzytelnia — używa go dopiero podpis KOD II."""
    if typ == "authentication":
        return f"ksef-{srodowisko}.p12"
    return f"ksef-offline-{srodowisko}.p12"


def sprawdz_nazwe_wlasna(nazwa: str) -> None:
    """Walidacja pola `certificateName` PRZED złożeniem wniosku: wzór i
    długość z OpenAPI (5-100 znaków). Odmowa tu zamiast po stronie KSeF,
    bo wniosek liczy się do limitu wniosków."""
    if not 5 <= len(nazwa) <= 100:
        raise KsefError(
            f"Nazwa certyfikatu musi mieć od 5 do 100 znaków, jest {len(nazwa)}.",
            kod="ksef.certyfikat_nazwa_zla",
        )
    if not _WZOR_NAZWY.fullmatch(nazwa):
        raise KsefError(
            "Nazwa certyfikatu może zawierać tylko litery, cyfry, spacje, "
            "podkreślenia i myślniki.",
            kod="ksef.certyfikat_nazwa_zla",
        )


def wygeneruj_klucz() -> EllipticCurvePrivateKey:
    """Klucz EC P-256 — typ i krzywa zalecane przez dokumentację MF."""
    return generate_private_key(SECP256R1())


def zbuduj_csr(dane: DaneWniosku, klucz: EllipticCurvePrivateKey) -> bytes:
    """CSR PKCS#10 w DER. Atrybuty dokładnie te, które zwrócił
    `/certificates/enrollments/data`, w kolejności wzorca MF; podpis
    ECDSA/SHA-256 (format RFC 3279, skrót z listy dozwolonych). Bez
    rozszerzeń — wzorzec MF też ich nie dokłada, a keyUsage ustala sam
    KSeF według typu certyfikatu."""
    atrybuty: list[x509.NameAttribute] = [
        x509.NameAttribute(NameOID.COMMON_NAME, dane.nazwa_powszechna)
    ]
    if dane.nazwisko:
        atrybuty.append(x509.NameAttribute(NameOID.SURNAME, dane.nazwisko))
    for imie in dane.imiona:
        atrybuty.append(x509.NameAttribute(NameOID.GIVEN_NAME, imie))
    if dane.nazwa_organizacji:
        atrybuty.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, dane.nazwa_organizacji))
    if dane.jednostka_organizacyjna:
        atrybuty.append(
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, dane.jednostka_organizacyjna)
        )
    if dane.identyfikator_organizacji:
        atrybuty.append(
            x509.NameAttribute(NameOID.ORGANIZATION_IDENTIFIER, dane.identyfikator_organizacji)
        )
    atrybuty.append(x509.NameAttribute(NameOID.COUNTRY_NAME, dane.kraj))
    if dane.numer_seryjny_podmiotu:
        atrybuty.append(x509.NameAttribute(NameOID.SERIAL_NUMBER, dane.numer_seryjny_podmiotu))
    if dane.unikalny_identyfikator:
        atrybuty.append(
            x509.NameAttribute(_OID_UNIKALNY_IDENTYFIKATOR, dane.unikalny_identyfikator)
        )
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name(atrybuty))
        .sign(klucz, hashes.SHA256())
    )
    return csr.public_bytes(Encoding.DER)


def limity(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    client: httpx.Client | None = None,
) -> dict:
    """`GET /certificates/limits` — czy ten podmiot może w ogóle złożyć
    wniosek i ile ma wolnych miejsc na certyfikaty."""
    base_url = cfg.ksef_base_url(srodowisko)
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/certificates/limits", headers=sesja.naglowek_autoryzacji
            ),
            metoda="GET",
            sciezka="/certificates/limits",
            wyjatek=_blad,
        )
        if r.status_code >= 400:
            raise _blad(r, f"/certificates/limits odrzucone ({r.status_code}): {r.text}")
        return r.json()
    finally:
        if wlasny_klient:
            http.close()


def dane_do_wniosku(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    client: httpx.Client | None = None,
) -> DaneWniosku:
    """`GET /certificates/enrollments/data` — DN podmiotu do CSR."""
    base_url = cfg.ksef_base_url(srodowisko)
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/certificates/enrollments/data",
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="GET",
            sciezka="/certificates/enrollments/data",
            wyjatek=_blad,
        )
        if r.status_code >= 400:
            raise _blad(
                r, f"/certificates/enrollments/data odrzucone ({r.status_code}): {r.text}"
            )
        return DaneWniosku.z_odpowiedzi(r.json())
    finally:
        if wlasny_klient:
            http.close()


def zloz_wniosek(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    typ: str,
    nazwa: str,
    csr_der: bytes,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
) -> WniosekZlozony:
    """`POST /certificates/enrollments` — złożenie wniosku o certyfikat.

    Świadomie poza listą ponowień 429 (`ponawianie.BEZPIECZNE_WYWOLANIA`):
    jak POST faktury, wniosek tworzy zasób po stronie KSeF i liczy się do
    limitu wniosków, więc program nie powtarza go sam."""
    sprawdz_nazwe_wlasna(nazwa)
    base_url = cfg.ksef_base_url(srodowisko)
    cialo = {
        "certificateName": nazwa,
        "certificateType": _wartosc_api(typ),
        "csr": base64.b64encode(csr_der).decode("ascii"),
    }
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/certificates/enrollments",
                json=cialo,
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/certificates/enrollments",
            wyjatek=_blad,
            conn=conn,
        )
        if r.status_code >= 400:
            if r.status_code < 500:
                # Odrzucenie przed utworzeniem wniosku: nic nie czeka na wystawienie, klucz nie ma sensu.
                _sciezka_klucza_oczekujacego(cfg, srodowisko, typ).unlink(missing_ok=True)
            raise _blad(r, f"/certificates/enrollments odrzucone ({r.status_code}): {r.text}")
        dane = r.json()
        return WniosekZlozony(
            numer_referencyjny=dane["referenceNumber"], zlozono=str(dane.get("timestamp", ""))
        )
    finally:
        if wlasny_klient:
            http.close()


def status_wniosku(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    numer_referencyjny: str,
    client: httpx.Client | None = None,
) -> StatusWniosku:
    """`GET /certificates/enrollments/{referenceNumber}` — jeden odczyt
    statusu. Kody z OpenAPI: 100 przyjęty, 200 wystawiony, 400 odrzucony,
    500 nieznany błąd, 550 anulowany przez system."""
    base_url = cfg.ksef_base_url(srodowisko)
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/certificates/enrollments/{numer_referencyjny}",
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="GET",
            sciezka="/certificates/enrollments/{referenceNumber}",
            wyjatek=_blad,
        )
        if r.status_code >= 400:
            raise _blad(r, f"status wniosku odrzucony ({r.status_code}): {r.text}")
        dane = r.json()
        status = dane.get("status", {})
        return StatusWniosku(
            kod=int(status.get("code", 0)),
            opis=str(status.get("description", "")),
            szczegoly=tuple(str(s) for s in status.get("details") or ()),
            numer_seryjny=dane.get("certificateSerialNumber"),
        )
    finally:
        if wlasny_klient:
            http.close()


def czekaj_na_wystawienie(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    numer_referencyjny: str,
    client: httpx.Client | None = None,
) -> str:
    """Polling statusu aż wniosek będzie wystawiony (kod 200) albo
    odrzucony (kod >= 400). Zwraca numer seryjny certyfikatu."""
    for _ in range(POLL_PROBY):
        status = status_wniosku(cfg, srodowisko, sesja, numer_referencyjny, client=client)
        if status.kod == 200:
            if not status.numer_seryjny:
                raise KsefError(
                    "KSeF zgłosił wystawienie certyfikatu (kod 200) bez numeru "
                    f"seryjnego: {status}",
                    kod="ksef.certyfikat_bez_numeru_seryjnego",
                )
            return status.numer_seryjny
        if status.kod >= 400:
            szczegoly = "; ".join(status.szczegoly)
            raise KsefError(
                "Wniosek certyfikacyjny odrzucony przez KSeF "
                f"(kod {status.kod}): {status.opis}"
                + (f". {szczegoly}" if szczegoly else ""),
                kod="ksef.certyfikat_status_odrzucony",
            )
        # Przez `ponawianie._spij`, nie `time.sleep` wprost: testy odłączają
        # czekanie jednym monkeypatchem na tym samym punkcie, co ponawianie 429.
        ponawianie._spij(POLL_ODSTEP_S)
    raise KsefError(
        "Wniosek nadal nie jest wystawiony po "
        f"{POLL_PROBY} odczytach statusu co {POLL_ODSTEP_S}s. Sprawdź go "
        f"później poleceniem z opcją --referencja {numer_referencyjny} — "
        "status na KSeF jest dostępny 30 dni.",
        kod="ksef.certyfikat_czekanie_przekroczone",
    )


def pobierz_certyfikat(
    cfg: Konfiguracja,
    srodowisko: str,
    sesja: SesjaKSeF,
    numer_seryjny: str,
    client: httpx.Client | None = None,
) -> CertyfikatPobrany:
    """`POST /certificates/retrieve` — treść certyfikatu w DER i metadane.
    Odczyt zasobu (lista numerów seryjnych w ciele żądania), dlatego jest
    na liście ponowień 429."""
    base_url = cfg.ksef_base_url(srodowisko)
    cialo = {"certificateSerialNumbers": [numer_seryjny]}
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/certificates/retrieve",
                json=cialo,
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/certificates/retrieve",
            wyjatek=_blad,
        )
        if r.status_code >= 400:
            raise _blad(r, f"/certificates/retrieve odrzucone ({r.status_code}): {r.text}")
        for pozycja in r.json().get("certificates", []):
            if pozycja.get("certificateSerialNumber") == numer_seryjny:
                der = base64.b64decode(pozycja["certificate"])
                # Walidacja DER od razu: błędne bajty mają odmówić tutaj,
                # a nie dopiero przy wczytaniu .p12.
                x509.load_der_x509_certificate(der)
                return CertyfikatPobrany(
                    der=der, nazwa_wlasna=str(pozycja.get("certificateName", ""))
                )
        raise KsefError(
            f"KSeF nie zwrócił certyfikatu o numerze seryjnym {numer_seryjny}: {r.text}",
            kod="ksef.certyfikat_pobranie_nieudane",
        )
    finally:
        if wlasny_klient:
            http.close()


def _blad(odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    """Kod przyczyny z listy `exceptionDetailList` KSeF, gdy jest — wołający
    (i testy) rozpoznają odmowę po `kod`, nie po treści komunikatu."""
    kod_szczegolu = ""
    try:
        lista = odpowiedz.json().get("exception", {}).get("exceptionDetailList") or []
        if lista:
            kod_szczegolu = str(lista[0].get("exceptionCode", ""))
    except ValueError:
        pass
    return KsefError(
        komunikat,
        kod=(
            "ksef.certyfikat_wniosek_odrzucony"
            if not kod_szczegolu
            else f"ksef.certyfikat_wniosek_odrzucony_{kod_szczegolu}"
        ),
    )


@dataclass(frozen=True)
class WynikWniosku:
    typ: str
    nazwa: str
    numer_referencyjny: str
    numer_seryjny: str
    sciezka_p12: Path
    wazne_do: datetime
    #: Ostrzeżenia o stanie SEKRETU (`core.sekrety`) — pole wyniku jak w
    #: `ksef.auth.SesjaKSeF.ostrzezenia_bezpieczenstwa`, nie `print` w
    #: warstwie domenowej.
    ostrzezenia: tuple[str, ...] = ()


def _sciezka_klucza_oczekujacego(cfg: Konfiguracja, srodowisko: str, typ: str) -> Path:
    """Klucz prywatny czekający na wystawienie wniosku. Zapis PRZED
    wyjściem do sieci: po złożonym wniosku klucz jest jedyną drogą do
    użycia certyfikatu, a awaria między złożeniem a zapisem .p12 nie może
    go zgubić."""
    return sekrety.sciezka_sekretu(cfg, f"ksef-{srodowisko}-{typ}.wniosek.pem")


def _sciezka_referencji(cfg: Konfiguracja, srodowisko: str, typ: str) -> Path:
    """Numer referencyjny złożonego wniosku, obok klucza. Zapis zaraz po złożeniu: bez niego przerwany
    wniosek da się dokonać tylko przez ręczne podanie numeru, a numer nie przetrwałby przerwania biegu."""
    return sekrety.sciezka_sekretu(cfg, f"ksef-{srodowisko}-{typ}.wniosek.ref")


def zloz_i_zapisz(
    cfg: Konfiguracja,
    srodowisko: str,
    typ: str,
    nazwa: str,
    *,
    numer_referencyjny: str | None = None,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
) -> WynikWniosku:
    """Cała droga: uwierzytelnienie XAdES → limity → dane DN → CSR → wniosek
    → wystawienie → pobranie → zapis do sekretów.

    Z `numer_referencyjny` (kontynuacja po przerwaniu): pomija złożenie
    wniosku i używa klucza zapisanego wcześniej w katalogu sekretów —
    bez niego certyfikat byłby bezużyteczny, więc kontynuacji bez pliku
    nie ma."""
    if srodowisko not in SRODOWISKA_WNIOSKU:
        raise KsefError(
            "Wniosek o certyfikat KSeF wolno składać tylko na środowiskach "
            f"{', '.join(SRODOWISKA_WNIOSKU)}; wybrane: {srodowisko!r}. "
            "Produkcja wymaga osobnej decyzji o pierwszej autoryzacji.",
            kod="ksef.certyfikat_srodowisko_niedozwolone",
        )
    if sekrety.zrodlo_sekretow(cfg) == sekrety.ZRODLO_SYSTEMD:
        # Przed siecią: klucz oczekujący i .p12 trafiają do katalogu, który systemd montuje
        # tylko do odczytu. Wniosek złożony tu zużyłby limit, a certyfikatu nie dałoby się zapisać.
        raise KsefError(
            "Wniosek o certyfikat KSeF nie może się udać na tym serwerze: sekrety są w "
            f'systemd-credentials ("{sekrety.ZRODLO_SYSTEMD}"), tylko do odczytu. Wniosek składa się '
            "na stanowisku z zapisywalnym katalogiem sekretów, a certyfikat instaluje się na serwerze "
            "jak inne poświadczenie.",
            kod="ksef.certyfikat_sekrety_systemd",
        )
    _wartosc_api(typ)
    plik_p12 = sekrety.sciezka_sekretu(cfg, nazwa_pliku_p12(srodowisko, typ))
    sciezka_klucza = _sciezka_klucza_oczekujacego(cfg, srodowisko, typ)
    sciezka_ref = _sciezka_referencji(cfg, srodowisko, typ)
    klucz: EllipticCurvePrivateKey
    # Plik .p12 sprawdzany przed siecią w obu gałęziach: kontynuacja zapisuje ten sam plik, więc bez
    # sprawdzenia nadpisałaby sekret, który pojawił się w międzyczasie (np. wgrany z aplikacji).
    # Certyfikat logowania (`authentication`) poza testem odnawia się na tym pliku: logowanie już nim idzie,
    # a stary plik zostaje kopią przy zapisie nowego. Pozostałe typy i test nadal nie nadpisują pliku.
    odnowienie_logowania = typ == "authentication" and srodowisko != "test"
    if plik_p12.exists() and not odnowienie_logowania:
        raise KsefError(
            f"{plik_p12} już istnieje. Program nie nadpisuje sekretów — "
            "przenieś albo usuń stary plik i uruchom ponownie.",
            kod="ksef.certyfikat_plik_istnieje",
        )
    if sciezka_ref.is_file() and sciezka_klucza.is_file():
        # Para klucz + numer z przerwanego biegu. Podany numer inny niż zapisany to inny wniosek: klucz pasuje do
        # tego zapisanego, więc kontynuacja cudzego numeru zużyłaby ten klucz, a jego certyfikatu nie dałoby się
        # już użyć. Odmowa przed siecią, a para zostaje.
        zapisany_ref = sciezka_ref.read_text(encoding="utf-8").strip()
        if numer_referencyjny is not None and numer_referencyjny != zapisany_ref:
            raise KsefError(
                f"Przerwany wniosek {typ} na {srodowisko} ma numer {zapisany_ref} i klucz w {sciezka_klucza}, "
                f"a podano {numer_referencyjny}. Klucz pasuje tylko do numeru {zapisany_ref}: kontynuuj ten "
                "wniosek albo przenieś oba pliki w inne miejsce, zanim złożysz nowy.",
                kod="ksef.certyfikat_numer_nie_pasuje",
            )
        numer_referencyjny = zapisany_ref
    elif numer_referencyjny is None and sciezka_ref.is_file():
        if sciezka_klucza.is_file():
            # Wniosek złożony przed przerwaniem: numer leży obok klucza, więc dokończenie nie wymaga podawania.
            numer_referencyjny = sciezka_ref.read_text(encoding="utf-8").strip()
        else:
            # Numer bez klucza nie da się dokończyć (np. przerwane kasowanie): plik znika, a wniosek idzie od nowa.
            sciezka_ref.unlink()
    if numer_referencyjny is None:
        sprawdz_nazwe_wlasna(nazwa)
        if sciezka_klucza.exists():
            # Poprzedni wniosek czeka na wystawienie (przerwany bieg). Nowy wniosek nadpisałby jego klucz
            # i zużył kolejny limit, więc odmowa przed siecią.
            raise KsefError(
                f"Wniosek {typ} na {srodowisko} czeka na wystawienie: klucz w {sciezka_klucza}. "
                "Nowy wniosek nadpisałby ten klucz i zużył kolejny limit. Dokończ poprzedni wniosek "
                "kontynuacją z numerem referencyjnym z aplikacji KSeF (`--referencja`, a w oknie i na stronie "
                "pole „Numer referencyjny przerwanego wniosku”). Jeśli wniosek "
                "przepadł, usuń ten plik i złóż nowy.",
                kod="ksef.certyfikat_klucz_oczekujacy_istnieje",
            )
    else:
        # Kontynuacja: wszystkie sprawdzenia lokalne PRZED uwierzytelnieniem,
        # żeby odmowa nie szła najpierw w sieć.
        if not sciezka_klucza.is_file():
            raise KsefError(
                f"Kontynuacja wniosku {numer_referencyjny} wymaga pary: klucza z {sciezka_klucza} "
                f"i numeru z {sciezka_ref}, a klucza nie ma. Bez niego certyfikat "
                "nie nadaje się do podpisu — złóż nowy wniosek.",
                kod="ksef.certyfikat_klucz_oczekujacy_brak",
            )
        wczytany = sekrety.wczytaj_klucz_pem(sciezka_klucza)
        if not isinstance(wczytany, EllipticCurvePrivateKey):
            raise KsefError(
                f"Klucz oczekujący w {sciezka_klucza} nie jest kluczem EC — "
                "wniosek składał się z innym typem klucza niż program dziś "
                "generuje. Złóż nowy wniosek.",
                kod="ksef.certyfikat_klucz_oczekujacy_typ",
            )
        klucz = wczytany

    sesja = uwierzytelnij(cfg, srodowisko=srodowisko, client=client, conn=conn)
    if numer_referencyjny is None:
        limity_biezace = limity(cfg, srodowisko, sesja, client=client)
        if not limity_biezace.get("canRequest"):
            raise KsefError(
                f"KSeF odmawia złożenia wniosku o certyfikat (limity: {limity_biezace}).",
                kod="ksef.certyfikat_limit",
            )
        dane = dane_do_wniosku(cfg, srodowisko, sesja, client=client)
        klucz = wygeneruj_klucz()
        csr = zbuduj_csr(dane, klucz)
        # Klucz na dysk PRZED złożeniem wniosku: wniosek po złożeniu liczy
        # się do limitu, a certyfikat bez klucza jest bezużyteczny.
        sekrety.zapisz_klucz_pem(sciezka_klucza, klucz)
        zlozony = zloz_wniosek(
            cfg, srodowisko, sesja, typ, nazwa, csr, client=client, conn=conn
        )
        numer_referencyjny = zlozony.numer_referencyjny
        zapisz_atomowo(sciezka_ref, numer_referencyjny.encode("utf-8"))

    try:
        numer_seryjny = czekaj_na_wystawienie(
            cfg, srodowisko, sesja, numer_referencyjny, client=client
        )
    except KsefError as blad:
        if blad.kod == "ksef.certyfikat_status_odrzucony":
            # KSeF odrzucił wniosek: nic nie czeka na wystawienie, więc klucz i numer nie mają już sensu.
            sciezka_klucza.unlink(missing_ok=True)
            sciezka_ref.unlink(missing_ok=True)
        raise
    pobrany = pobierz_certyfikat(cfg, srodowisko, sesja, numer_seryjny, client=client)
    if plik_p12.exists():
        # Odnowienie: stary certyfikat zostaje obok jako kopia z datą UTC, zanim nowy zastąpi plik.
        kopia = plik_p12.with_name(f"{plik_p12.name}.poprzedni-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
        zapisz_atomowo(kopia, plik_p12.read_bytes(), tryb=0o600)
    ostrzezenia = sekrety.zapisz_p12_ksef(
        cfg, nazwa_pliku_p12(srodowisko, typ), cert_der=pobrany.der, klucz=klucz, srodowisko=srodowisko
    )
    sciezka_klucza.unlink(missing_ok=True)
    sciezka_ref.unlink(missing_ok=True)
    cert = x509.load_der_x509_certificate(pobrany.der)
    # Kontynuacja (--referencja) wołana bywa bez --nazwa: nazwa własna z
    # metadanych certyfikatu jest wtedy jedynym źródłem.
    nazwa_wlasna = pobrany.nazwa_wlasna or nazwa
    return WynikWniosku(
        typ=typ,
        nazwa=nazwa_wlasna,
        numer_referencyjny=numer_referencyjny,
        numer_seryjny=numer_seryjny,
        sciezka_p12=plik_p12,
        wazne_do=cert.not_valid_after_utc,
        ostrzezenia=ostrzezenia,
    )
