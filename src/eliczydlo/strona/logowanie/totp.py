"""Drugi składnik TOTP (RFC 6238) z biblioteką `pyotp` z pliku lock.

Sekret leży w `drugi_skladnik.dane` zaszyfrowany AES-GCM kluczem `klucz_totp`. Dane
wiążą szyfrogram z kontem, więc przepisany wiersz innego konta się nie odszyfruje.
`ostatni_krok` zapisany obok sekretu blokuje ponowne użycie tego samego kodu.
"""

from __future__ import annotations

import base64
import hmac
import secrets
from collections.abc import Mapping
from datetime import datetime

import pyotp
import segno
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from eliczydlo.silnik.odmowa import Odmowa

WYSTAWCA = "eLiczydło"
#: Dopuszczalne przesunięcie zegara telefonu: krok wcześniej i krok później.
OKNO_KROKOW = 1
_DLUGOSC_NONCE = 12


def nowy_sekret() -> str:
    return pyotp.random_base32()


def _ad(konto_id: int) -> bytes:
    return f"eliczydlo-totp:{konto_id}".encode("ascii")


def zaszyfruj(klucz: bytes, konto_id: int, sekret: str) -> dict[str, str | int]:
    """Dane składnika bez jawnego sekretu, gotowe do zapisu w `drugi_skladnik.dane`.

    Nonce i szyfrogram są w base64, bo tak zapisuje je też stara strona we wspólnym `web.db`.
    """
    nonce = secrets.token_bytes(_DLUGOSC_NONCE)
    szyfrogram = AESGCM(klucz).encrypt(nonce, sekret.encode("ascii"), _ad(konto_id))
    return {
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "szyfrogram": base64.b64encode(szyfrogram).decode("ascii"),
        "ostatni_krok": 0,
    }


def _z_base64(wartosc: object) -> bytes:
    if not isinstance(wartosc, str):
        raise ValueError("Pole składnika TOTP nie jest tekstem.")
    return base64.b64decode(wartosc, validate=True)


def odszyfruj(klucz: bytes, konto_id: int, dane: Mapping[str, object]) -> str:
    """Sekret TOTP albo odmowa z radą, gdy wpis jest uszkodzony lub zaszyfrowany innym kluczem."""
    try:
        jawny = AESGCM(klucz).decrypt(
            _z_base64(dane.get("nonce")), _z_base64(dane.get("szyfrogram")), _ad(konto_id)
        )
    except (InvalidTag, ValueError) as blad:
        raise Odmowa(
            kod="strona.totp_uszkodzony",
            komunikat="Sekretu TOTP nie da się odszyfrować: inny klucz totp_klucz albo uszkodzony wpis.",
            co_dalej="Poproś administratora o nowy link rejestracji: `eliczydlo strona konto-resetuj-2fa LOGIN --config PLIK`.",
        ) from blad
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
    # Kod przepisany ze spacją („123 456”) przechodzi, jak na starej stronie
    kod = "".join(z for z in kod if not z.isspace())
    if len(kod) != 6 or not kod.isascii() or not kod.isdigit():
        return None
    totp = pyotp.TOTP(sekret)
    biezacy = int(teraz.timestamp()) // totp.interval
    podany = kod.encode("ascii")
    for numer in range(biezacy - OKNO_KROKOW, biezacy + OKNO_KROKOW + 1):
        if numer <= ostatni_krok:
            continue
        if hmac.compare_digest(totp.at(numer * totp.interval).encode("utf-8"), podany):
            return numer
    return None
