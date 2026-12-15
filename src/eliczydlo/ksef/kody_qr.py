"""Kody QR faktury wg dokumentacji KSeF (`kody-qr.md`): KOD I i KOD II.

KOD I to link do faktury w KSeF: host, data wystawienia, NIP sprzedawcy i
SHA-256 pliku faktury w Base64URL. KOD II (tylko faktury offline) to link do
certyfikatu wystawcy: do ścieżki dochodzi numer seryjny certyfikatu offline
i podpis tej ścieżki kluczem prywatnym tego certyfikatu.

Podpis liczy się z ciągu bez `https://` i bez końcowego `/`. ECDSA P-256 daje
podpis IEEE P1363 (r || s, po 32 bajty big-endian), a RSA-PSS SHA-256 z MGF1
SHA-256 i solą 32 bajty. Wynik jest w Base64URL bez dopełnienia.
"""

from __future__ import annotations

import base64
from datetime import date
from hashlib import sha256

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from eliczydlo.bledy import KsefError

#: Host kodów QR dla każdego środowiska. Demo ma własny host; wrzucenie go pod
#: produkcyjny sprawdzałoby fakturę w niewłaściwym systemie.
HOSTY_KODU_QR = {
    "test": "qr-test.ksef.mf.gov.pl",
    "demo": "qr-demo.ksef.mf.gov.pl",
    "prod": "qr.ksef.mf.gov.pl",
}

_SALT_PSS = 32
_DLUGOSC_P256_SKLADOWEJ = 32


def host_kodu_qr(srodowisko: str) -> str:
    try:
        return HOSTY_KODU_QR[srodowisko]
    except KeyError:
        raise KsefError(
            f"Nieznane środowisko KSeF {srodowisko!r} dla kodu QR — dozwolone: "
            f"{', '.join(HOSTY_KODU_QR)}.",
            kod="ksef.kod_qr_srodowisko",
        ) from None


def skrot_faktury(xml_bytes: bytes) -> str:
    """SHA-256 pliku faktury w Base64URL bez dopełnienia (KOD I i KOD II)."""
    return base64.urlsafe_b64encode(sha256(xml_bytes).digest()).decode("ascii").rstrip("=")


def kod_i_url(srodowisko: str, nip_sprzedawcy: str, data_wystawienia: date, xml_bytes: bytes) -> str:
    data_str = data_wystawienia.strftime("%d-%m-%Y")
    return f"https://{host_kodu_qr(srodowisko)}/invoice/{nip_sprzedawcy}/{data_str}/{skrot_faktury(xml_bytes)}"


def sciezka_kodu_ii(srodowisko: str, nip: str, numer_seryjny: str, skrot: str) -> str:
    """Ciąg, który podpisuje się kluczem certyfikatu offline. Kontekst to NIP
    sprzedawcy, bo program wystawia faktury we własnym imieniu."""
    return f"{host_kodu_qr(srodowisko)}/certificate/Nip/{nip}/{nip}/{numer_seryjny}/{skrot}"


def zloz_url_kod_ii(sciezka: str, podpis: str) -> str:
    return f"https://{sciezka}/{podpis}"


def podpisz(klucz: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey, sciezka: str) -> str:
    """Podpis ścieżki KOD II w Base64URL bez dopełnienia. Typ klucza rozstrzyga
    algorytm: ECDSA P-256 albo RSA-PSS. Inny klucz nie ma tu wyniku."""
    dane = sciezka.encode("ascii")
    if isinstance(klucz, ec.EllipticCurvePrivateKey):
        r, s = decode_dss_signature(klucz.sign(dane, ec.ECDSA(hashes.SHA256())))
        surowy = r.to_bytes(_DLUGOSC_P256_SKLADOWEJ, "big") + s.to_bytes(_DLUGOSC_P256_SKLADOWEJ, "big")
    elif isinstance(klucz, rsa.RSAPrivateKey):
        surowy = klucz.sign(
            dane,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=_SALT_PSS),
            hashes.SHA256(),
        )
    else:
        raise KsefError(
            f"Klucz {type(klucz).__name__} nie nadaje się do KOD II — dozwolone ECDSA P-256 i RSA-PSS.",
            kod="ksef.kod_ii_zly_klucz",
        )
    return base64.urlsafe_b64encode(surowy).decode("ascii").rstrip("=")


def kod_ii_url(
    srodowisko: str,
    nip: str,
    numer_seryjny: str,
    skrot: str,
    klucz: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey,
) -> str:
    sciezka = sciezka_kodu_ii(srodowisko, nip, numer_seryjny, skrot)
    return zloz_url_kod_ii(sciezka, podpisz(klucz, sciezka))
