"""Uwierzytelnienie KSeF 2.0: challenge -> XAdES-BES -> token sesyjny ->
odświeżanie.

Łańcuch zweryfikowany E2E na `api-test.ksef.mf.gov.pl`. Środowisko jawne
w każdej komendzie, certyfikat z `core.sekrety` z jawnym, ograniczonym
fallbackiem self-signed WYŁĄCZNIE na środowisku testowym (produkcja
wymaga prawdziwego certyfikatu KSeF).
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.dsa import DSAPrivateKey
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import SignatureConstructionMethod
from signxml.xades import XAdESSigner

from eliczydlo.bledy import KsefError, SekretyError

from eliczydlo.core import sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksef import ponawianie

AUTH_NS = "http://ksef.mf.gov.pl/auth/token/2.1"
_HTTP_TIMEOUT_S = 30.0
_POLL_PROBY = 30
_POLL_ODSTEP_S = 2.0


def _blad_auth(_odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    return KsefError(komunikat, kod="ksef.auth")


@dataclass(frozen=True)
class TokenSesyjny:
    token: str
    wazny_do: datetime


@dataclass(frozen=True)
class SesjaKSeF:
    access_token: TokenSesyjny
    refresh_token: TokenSesyjny
    #: Ostrzeżenia o stanie SEKRETU użytego do tego uwierzytelnienia
    #: (bliźniak `ostrzezenia_bialej_listy` z) — np. hasło do
    #: `.p12` jawnym tekstem w `secrets.toml`. Puste w normalnym
    #: przebiegu (DPAPI, brak hasła, self-signed testowy). Wołający
    #: (`ksef.dosylka`/`pull`/`rozstrzygnij`, `faktury.wystaw`) niesie je
    #: dalej we WŁASNYM wyniku — ta klasa jest jedynym miejscem, przez
    #: które przechodzi KAŻDE uwierzytelnienie, więc jest jedynym
    #: miejscem, gdzie ostrzeżenie może wejść do wyniku bez dopisywania
    #: parametru `kontekst`-podobnego przez pół warstwy `ksef/`.
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()

    def wygasa_wkrotce(self, margines: timedelta = timedelta(minutes=1)) -> bool:
        return datetime.now(timezone.utc) + margines >= self.access_token.wazny_do

    @property
    def naglowek_autoryzacji(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token.token}"}


def _cert_testowy_ephemeral(nip: str) -> tuple[str, sekrety.KluczPodpisu]:
    """Self-signed certyfikat TYLKO dla środowiska testowego. Środowisko
    testowe KSeF akceptuje self-signed certyfikaty
    (`verifyCertificateChain=false`); produkcja weryfikuje OCSP/CRL i
    wymaga prawdziwego certyfikatu KSeF (patrz `_pozyskaj_certyfikat`)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.GIVEN_NAME, "Test"),
            x509.NameAttribute(NameOID.SURNAME, "Eliczydlo"),
            x509.NameAttribute(NameOID.SERIAL_NUMBER, f"TINPL-{nip}"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Test Eliczydlo"),
            x509.NameAttribute(NameOID.COUNTRY_NAME, "PL"),
        ]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    return cert_pem, key


def _brak_certyfikatu(cfg: Konfiguracja, srodowisko: str) -> KsefError:
    if srodowisko == "demo":
        plik = sekrety.sciezka_sekretu(cfg, 'ksef-demo.p12')
        return KsefError(
            f"Brak certyfikatu KSeF dla środowiska 'demo' ({plik}). Pierwszy certyfikat logowania wystawia "
            "aplikacja KSeF na demo, nie program. Z aplikacji dostaniesz klucz (.key) i certyfikat (.crt) "
            "w formacie PEM, a program czyta tylko plik .p12. Połącz je poleceniem "
            f"`openssl pkcs12 -export -inkey KLUCZ.key -in CERTYFIKAT.crt -out \"{plik}\"`. "
            "Hasło eksportu wpisz w secrets.toml w sekcji [ksef] jako haslo_p12_demo: "
            "`sekrety zaszyfruj-haslo-p12` przyjmuje tylko test i prod, więc na demo hasło zostaje jawne "
            "i program przed tym ostrzega.", kod="ksef.auth")
    return KsefError(
        f"Brak certyfikatu KSeF dla środowiska '{srodowisko}' "
        f"({sekrety.sciezka_sekretu(cfg, f'ksef-{srodowisko}.p12')}) — produkcja "
        "wymaga prawdziwego certyfikatu KSeF (blokada "
        "planu: pierwsza autoryzacja produkcyjna to osobny punkt "
        "kontrolny). Self-signed fallback działa wyłącznie na "
        "środowisku testowym.", kod="ksef.auth")


def sprawdz_certyfikat(cfg: Konfiguracja, srodowisko: str) -> None:
    """Odmowa bez sieci, zanim `wystaw` zarezerwuje numer (reguła twarda 8). To ta sama odmowa, którą
    `_pozyskaj_certyfikat` zgłasza przy uwierzytelnieniu: poza środowiskiem testowym bez pliku certyfikatu
    nie ma wysyłki, więc nie ma też powodu rezerwować numeru."""
    if srodowisko != "test" and sekrety.wczytaj_certyfikat_ksef(cfg, srodowisko) is None:
        raise _brak_certyfikatu(cfg, srodowisko)


def _pozyskaj_certyfikat(
    cfg: Konfiguracja, srodowisko: str, nip: str
) -> tuple[str, sekrety.KluczPodpisu, str | None]:
    """Zwraca certyfikat jako PEM, klucz prywatny jako OBIEKT, i
    ostrzeżenie o stanie sekretu (`None`, jeśli nic do zgłoszenia — patrz
    `core.sekrety.CertyfikatKSeF.ostrzezenie_bezpieczenstwa`,).

    Klucz nie jest po drodze serializowany do PEM-u — patrz
    `core.sekrety.CertyfikatKSeF`."""
    znaleziony = sekrety.wczytaj_certyfikat_ksef(cfg, srodowisko)
    if znaleziony is not None:
        return znaleziony.cert_pem, znaleziony.klucz, znaleziony.ostrzezenie_bezpieczenstwa
    # Certyfikat w starym układzie płaskim to nie brak certyfikatu: na środowisku
    # testowym fallback self-signed zmilczałby, że właściciel ma prawdziwy plik.
    przeniesienie = sekrety.komunikat_ukladu_plaskiego(cfg, f"ksef-{srodowisko}.p12")
    if przeniesienie is not None:
        raise SekretyError(przeniesienie, kod="sekrety.uklad_plaski")
    if srodowisko != "test":
        raise _brak_certyfikatu(cfg, srodowisko)
    cert_pem, klucz = _cert_testowy_ephemeral(nip)
    return cert_pem, klucz, None


def _zbuduj_auth_token_request(challenge: str, nip: str) -> bytes:
    xml = f"""<AuthTokenRequest xmlns="{AUTH_NS}">
  <Challenge>{challenge}</Challenge>
  <ContextIdentifier>
    <Nip>{nip}</Nip>
  </ContextIdentifier>
  <SubjectIdentifierType>certificateSubject</SubjectIdentifierType>
</AuthTokenRequest>"""
    return xml.encode("utf-8")


def _algorytm_podpisu(klucz: sekrety.KluczPodpisu) -> str:
    """Nazwa algorytmu XAdES dobrana do TYPU KLUCZA, nie wpisana na stałe.

    Powód jest empiryczny, nie teoretyczny: certyfikat uwierzytelniający
    wydany przez CCK KSeF ma klucz **EC
    P-256**, a nie RSA. Zaszyte `"rsa-sha256"` nie byłoby zauważone, bo fallback testowy
    (`_cert_testowy_ephemeral`) generuje klucz RSA 2048 — atrapa
    przechodziła, produkcja by się wywaliła przy pierwszym podpisie.

    `sekrety.KluczPodpisu` dopuszcza trzy typy i wszystkie trzy są tu
    obsłużone. Klucz spoza tej trójki to błąd programisty, nie stan
    wejścia — stąd `TypeError`, nie `KsefError` (kod `ksef.auth`)."""
    if isinstance(klucz, EllipticCurvePrivateKey):
        return "ecdsa-sha256"
    if isinstance(klucz, RSAPrivateKey):
        return "rsa-sha256"
    if isinstance(klucz, DSAPrivateKey):
        return "dsa-sha256"
    raise TypeError(
        f"Klucz typu {type(klucz).__name__} nie ma przypisanego algorytmu "
        "podpisu XAdES."
    )


def _podpisz_xades(
    xml_bytes: bytes, cert_pem: str, klucz: sekrety.KluczPodpisu
) -> bytes:
    doc = etree.fromstring(xml_bytes)
    signer = XAdESSigner(
        method=SignatureConstructionMethod.enveloped,
        signature_algorithm=_algorytm_podpisu(klucz),
        digest_algorithm="sha256",
    )
    signed = signer.sign(doc, key=klucz, cert=cert_pem)
    return etree.tostring(signed, xml_declaration=True, encoding="UTF-8")


def _token_info(dane: dict) -> TokenSesyjny:
    return TokenSesyjny(token=dane["token"], wazny_do=datetime.fromisoformat(dane["validUntil"]))


def uwierzytelnij(
    cfg: Konfiguracja,
    srodowisko: str | None = None,
    client: httpx.Client | None = None,
    nip: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> SesjaKSeF:
    """Pełny łańcuch: `/auth/challenge` -> podpis XAdES -> `/auth/xades-signature`
    -> polling `/auth/{referenceNumber}` -> `/auth/token/redeem`.

    `srodowisko` domyślnie z `config.toml [ksef].srodowisko_domyslne` —
    wołający (CLI) powinien zawsze przekazywać go jawnie (przełącznik
    środowiska jawny w każdej komendzie).

    `nip` domyślnie `cfg.firma_nip` — parametr istnieje wyłącznie po to,
    żeby narzędzia testowe (np. `src/scripts/ksef_testdata.py`)
    mogły uwierzytelnić się w kontekście innego, syntetycznego NIP-u na
    środowisku testowym (self-signed fallback), bez duplikowania tego
    łańcucha. Produkcja i tak wymaga prawdziwego certyfikatu, który sam
    niesie swój NIP — ten parametr nic tam nie zmienia.

    `conn` (opcjonalny) służy wyłącznie do wpisu w dzienniku zdarzeń, gdy
    któreś z żądań łańcucha musi czekać na KSeF po HTTP 429.
    """
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    nip = nip or cfg.firma_nip
    base_url = cfg.ksef_base_url(srodowisko)
    cert_pem, klucz, ostrzezenie = _pozyskaj_certyfikat(cfg, srodowisko, nip)

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(f"{base_url}/auth/challenge"),
            metoda="POST",
            sciezka="/auth/challenge",
            wyjatek=_blad_auth,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(f"/auth/challenge odrzucone ({r.status_code}): {r.text}", kod="ksef.auth")
        challenge = r.json()["challenge"]

        unsigned = _zbuduj_auth_token_request(challenge, nip)
        signed_xml = _podpisz_xades(unsigned, cert_pem, klucz)

        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/auth/xades-signature",
                params={"verifyCertificateChain": "false" if srodowisko == "test" else "true"},
                content=signed_xml,
                headers={"Content-Type": "application/xml"},
            ),
            metoda="POST",
            sciezka="/auth/xades-signature",
            wyjatek=_blad_auth,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(
                f"/auth/xades-signature odrzucone ({r.status_code}): {r.text}", kod="ksef.auth")
        dane = r.json()
        reference_number = dane["referenceNumber"]
        auth_token = dane["authenticationToken"]["token"]

        status_koncowy: dict | None = None
        for _ in range(_POLL_PROBY):
            r = ponawianie.wywolaj_z_ponowieniem(
                lambda: http.get(
                    f"{base_url}/auth/{reference_number}",
                    headers={"Authorization": f"Bearer {auth_token}"},
                ),
                metoda="GET",
                sciezka="/auth/{referenceNumber}",
                wyjatek=_blad_auth,
                conn=conn,
            )
            if r.status_code < 400:
                status = r.json()
                kod = status.get("status", {}).get("code")
                if kod == 200:
                    status_koncowy = status
                    break
                if isinstance(kod, int) and kod >= 400:
                    raise KsefError(f"Uwierzytelnienie KSeF nieudane: {status}", kod="ksef.auth")
            time.sleep(_POLL_ODSTEP_S)
        if status_koncowy is None:
            raise KsefError(
                "Uwierzytelnienie KSeF: przekroczono limit czasu pollingu statusu "
                f"({_POLL_PROBY} prób co {_POLL_ODSTEP_S}s)", kod="ksef.auth")

        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/auth/token/redeem",
                headers={"Authorization": f"Bearer {auth_token}"},
            ),
            metoda="POST",
            sciezka="/auth/token/redeem",
            wyjatek=_blad_auth,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(f"/auth/token/redeem nieudane ({r.status_code}): {r.text}", kod="ksef.auth")
        tokeny = r.json()
        return SesjaKSeF(
            access_token=_token_info(tokeny["accessToken"]),
            refresh_token=_token_info(tokeny["refreshToken"]),
            ostrzezenia_bezpieczenstwa=(ostrzezenie,) if ostrzezenie else (),
        )
    finally:
        if wlasny_klient:
            http.close()


def odswiez(
    cfg: Konfiguracja,
    sesja: SesjaKSeF,
    srodowisko: str | None = None,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
) -> SesjaKSeF:
    """Odświeża `access_token` na podstawie ważnego `refresh_token` —
    bez ponownego podpisu XAdES. `conn` służy wyłącznie do wpisu
    w dzienniku zdarzeń przy czekaniu po HTTP 429."""
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    base_url = cfg.ksef_base_url(srodowisko)
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/auth/token/refresh",
                headers={"Authorization": f"Bearer {sesja.refresh_token.token}"},
            ),
            metoda="POST",
            sciezka="/auth/token/refresh",
            wyjatek=_blad_auth,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(f"/auth/token/refresh nieudane ({r.status_code}): {r.text}", kod="ksef.auth")
        dane = r.json()
        return SesjaKSeF(
            access_token=_token_info(dane["accessToken"]),
            refresh_token=sesja.refresh_token,
        )
    finally:
        if wlasny_klient:
            http.close()


def zapewnij_swiezy_token(
    cfg: Konfiguracja,
    sesja: SesjaKSeF,
    srodowisko: str | None = None,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
) -> SesjaKSeF:
    """Zwraca `sesja` niezmienioną, jeśli `access_token` jest jeszcze
    ważny; w przeciwnym razie odświeża go."""
    if sesja.wygasa_wkrotce():
        return odswiez(cfg, sesja, srodowisko=srodowisko, client=client, conn=conn)
    return sesja
