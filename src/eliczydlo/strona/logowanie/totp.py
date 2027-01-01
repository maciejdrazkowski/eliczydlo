"""Drugi składnik TOTP (RFC 6238) z biblioteką `pyotp` z pliku lock.

Sekret leży w `drugi_skladnik.dane` zaszyfrowany AES-GCM kluczem `klucz_totp`. Dane
wiążą szyfrogram z kontem, więc przepisany wiersz innego konta się nie odszyfruje.
`ostatni_krok` zapisany obok sekretu blokuje ponowne użycie tego samego kodu.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Mapping
from datetime import datetime

import pyotp
import segno
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

WYSTAWCA = "eLiczydło"
#: Dopuszczalne przesunięcie zegara telefonu: krok wcześniej i krok później.
OKNO_KROKOW = 1
_DLUGOSC_NONCE = 12


def nowy_sekret() -> str:
    return pyotp.random_base32()


def _ad(konto_id: int) -> bytes:
    return f"eliczydlo-totp:{konto_id}".encode("ascii")


def zaszyfruj(klucz: bytes, konto_id: int, sekret: str) -> dict[str, str]:
    """Dane składnika bez jawnego sekretu, gotowe do zapisu w `drugi_skladnik.dane`."""
    nonce = secrets.token_bytes(_DLUGOSC_NONCE)
    szyfrogram = AESGCM(klucz).encrypt(nonce, sekret.encode("ascii"), _ad(konto_id))
    return {"nonce": nonce.hex(), "szyfrogram": szyfrogram.hex()}


def odszyfruj(klucz: bytes, konto_id: int, dane: Mapping[str, object]) -> str:
    nonce = dane.get("nonce")
    szyfrogram = dane.get("szyfrogram")
    if not isinstance(nonce, str) or not isinstance(szyfrogram, str):
        raise ValueError("Dane składnika TOTP nie mają szyfrogramu.")
    try:
        jawny = AESGCM(klucz).decrypt(bytes.fromhex(nonce), bytes.fromhex(szyfrogram), _ad(konto_id))
    except (InvalidTag, ValueError) as blad:
        raise ValueError("Sekret TOTP nie odszyfrowuje się: klucz albo dane konta są inne.") from blad
    return jawny.decode("ascii")


def uri(sekret: str, login: str) -> str:
    return pyotp.TOTP(sekret).provisioning_uri(name=login, issuer_name=WYSTAWCA)


def kod_qr_svg(tekst: str) -> str:
    """Kod QR jako znacznik `<svg>` bez stylu inline, więc mieści się w CSP."""
    return str(segno.make(tekst, error="m").svg_inline(scale=5, border=4))


def krok(sekret: str, kod: str, teraz: datetime, *, ostatni_krok: int) -> int | None:
    """Numer kroku, do którego pasuje `kod`, albo `None`.

    Kroki nie większe niż `ostatni_krok` są odrzucane: ten sam kod drugi raz nie przechodzi.
    """
    totp = pyotp.TOTP(sekret)
    biezacy = int(teraz.timestamp()) // totp.interval
    podany = kod.encode("utf-8")
    for numer in range(biezacy - OKNO_KROKOW, biezacy + OKNO_KROKOW + 1):
        if numer <= ostatni_krok:
            continue
        if hmac.compare_digest(totp.at(numer * totp.interval).encode("utf-8"), podany):
            return numer
    return None
