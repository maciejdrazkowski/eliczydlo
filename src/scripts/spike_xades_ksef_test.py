""" zadanie: spike XAdES-BES E2E na ksef-test.mf.gov.pl.

Cel: podpisac AuthTokenRequest signxml-em (XAdES enveloped) i przejsc pelny
lancuch uwierzytelnienia KSeF 2.0: /auth/challenge -> podpis XAdES ->
/auth/xades-signature -> polling /auth/{referenceNumber} -> /auth/token/redeem
-> prawdziwy accessToken.

Certyfikat: self-signed, zgodny z wymaganiami auth/podpis-xades.md dla
"Certyfikaty podpisu kwalifikowanego (wydawane dla osob fizycznych)":
givenName, surname, serialNumber (wzorzec TINPL-{nip}), commonName, countryName.
"""

from __future__ import annotations

import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import SignatureConstructionMethod
from signxml.xades import XAdESSigner, XAdESVerifier

BASE_URL = "https://api-test.ksef.mf.gov.pl/api/v2"
NIP = "1122003017"

AUTH_NS = "http://ksef.mf.gov.pl/auth/token/2.1"


def log(etykieta: str, wartosc: object = "") -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {etykieta} {wartosc}", flush=True)


def zbuduj_certyfikat():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.GIVEN_NAME, "Jan"),
            x509.NameAttribute(NameOID.SURNAME, "Kowalski"),
            x509.NameAttribute(NameOID.SERIAL_NUMBER, f"TINPL-{NIP}"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Jan Kowalski"),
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
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return cert_pem, key_pem


def zbuduj_auth_token_request(challenge: str) -> bytes:
    xml = f"""<AuthTokenRequest xmlns="{AUTH_NS}">
  <Challenge>{challenge}</Challenge>
  <ContextIdentifier>
    <Nip>{NIP}</Nip>
  </ContextIdentifier>
  <SubjectIdentifierType>certificateSubject</SubjectIdentifierType>
</AuthTokenRequest>"""
    return xml.encode("utf-8")


def podpisz(xml_bytes: bytes, cert_pem: str, key_pem: str) -> bytes:
    doc = etree.fromstring(xml_bytes)
    signer = XAdESSigner(
        method=SignatureConstructionMethod.enveloped,
        signature_algorithm="rsa-sha256",
        digest_algorithm="sha256",
    )
    signed = signer.sign(doc, key=key_pem, cert=cert_pem)
    # lokalna weryfikacja wlasnym XAdESVerifier - kontrola przed wyslaniem
    XAdESVerifier().verify(signed, x509_cert=cert_pem, expect_references=3, expect_signature_policy=None)
    return etree.tostring(signed, xml_declaration=True, encoding="UTF-8")


def main() -> int:
    client = httpx.Client(timeout=30.0)

    log("KROK 1: POST /auth/challenge")
    r = client.post(f"{BASE_URL}/auth/challenge")
    log("  status:", r.status_code)
    log("  body:", r.text)
    r.raise_for_status()
    challenge = r.json()["challenge"]

    log("KROK 2: generowanie certyfikatu testowego (self-signed, TINPL-%s)" % NIP)
    cert_pem, key_pem = zbuduj_certyfikat()

    log("KROK 3: budowa i podpis AuthTokenRequest (XAdES enveloped, rsa-sha256/sha256)")
    unsigned = zbuduj_auth_token_request(challenge)
    signed_xml = podpisz(unsigned, cert_pem, key_pem)
    # Artefakty (certyfikat testowy, podpisany XML, tokeny) NIE lądują w repo —
    # to nie są sekrety produkcyjne, ale nie ma powodu zaśmiecać drzewa gitem
    # ignorowanym plikami z każdego uruchomienia. Tymczasowy katalog poza repo.
    artefakty_dir = Path(tempfile.mkdtemp(prefix="ksef-spike-"))
    (artefakty_dir / "signed_auth_token_request.xml").write_bytes(signed_xml)
    log(f"  podpisany XML zapisany do {artefakty_dir / 'signed_auth_token_request.xml'}, bajtow:", len(signed_xml))

    log("KROK 4: POST /auth/xades-signature (verifyCertificateChain=false)")
    r = client.post(
        f"{BASE_URL}/auth/xades-signature",
        params={"verifyCertificateChain": "false"},
        content=signed_xml,
        headers={"Content-Type": "application/xml"},
    )
    log("  status:", r.status_code)
    log("  body:", r.text)
    if r.status_code >= 400:
        log("SPIKE WYNIK: /auth/xades-signature ODRZUCONE, szczebel 1 bramki decyzyjnej PADA")
        return 1
    dane = r.json()
    reference_number = dane["referenceNumber"]
    auth_token = dane["authenticationToken"]["token"]

    log("KROK 5: polling GET /auth/%s" % reference_number)
    status_koncowy = None
    for probka in range(20):
        r = client.get(
            f"{BASE_URL}/auth/{reference_number}",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        log(f"  proba {probka} status HTTP {r.status_code}:", r.text)
        if r.status_code < 400:
            dane_statusu = r.json()
            kod = dane_statusu.get("status", {}).get("code") if isinstance(dane_statusu.get("status"), dict) else dane_statusu.get("status")
            if kod not in (None, "100", 100) and "toku" not in str(dane_statusu).lower() and "progress" not in str(dane_statusu).lower():
                status_koncowy = dane_statusu
                break
        time.sleep(2)

    log("KROK 6: POST /auth/token/redeem")
    r = client.post(
        f"{BASE_URL}/auth/token/redeem",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    log("  status:", r.status_code)
    log("  body:", r.text)
    if r.status_code >= 400:
        log("SPIKE WYNIK: redeem nieudany (mozliwe, ze status auth jeszcze nie 'sukces')")
        return 1

    dane_tokenow = r.json()
    access_token = dane_tokenow["accessToken"]["token"]
    log("SPIKE WYNIK: SUKCES - uzyskano accessToken, dlugosc:", len(access_token))
    (artefakty_dir / "access_token.txt").write_text(access_token)
    log("  accessToken zapisany do", artefakty_dir / "access_token.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
