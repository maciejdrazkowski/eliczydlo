
"""TOTP (`pyotp`) z sekretem zaszyfrowanym kluczem `totp_klucz`.

Sekret TOTP w `web.db` leży jako AES-256-GCM pod kluczem z poświadczenia
systemd strony: sam plik
`web.db` (np. z kopii zapasowej) nie wystarcza do generowania kodów.
Dane uwierzytelniające szyfrogramu wiążą go z kontem, więc sekretu nie da
się przenieść na inne konto podmianą wiersza.

Kod jest jednorazowy: składnik pamięta ostatni użyty krok czasu i nie
przyjmie go drugi raz (ani wcześniejszego) — podsłuchany kod nie loguje
drugi raz w tym samym oknie 30 s.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError

import base64
import hmac
import os
from datetime import datetime
from typing import Any

import pyotp
import segno
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

WYSTAWCA = "Księgowość kowalski.example"
#: Dopuszczalne przesunięcie zegara telefonu: krok wcześniej i krok później.
OKNO_KROKOW = 1


def nowy_sekret() -> str:
    return pyotp.random_base32()


def _ad(konto_id: int) -> bytes:
    return f"eliczydlo-totp:{konto_id}".encode("ascii")


def zaszyfruj(klucz: bytes, konto_id: int, sekret: str) -> dict[str, Any]:
    """Dane składnika do `drugi_skladnik.dane` (bez jawnego sekretu)."""
    nonce = os.urandom(12)
    szyfrogram = AESGCM(klucz).encrypt(nonce, sekret.encode("ascii"), _ad(konto_id))
    return {
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "szyfrogram": base64.b64encode(szyfrogram).decode("ascii"),
        "ostatni_krok": 0,
    }


def odszyfruj(klucz: bytes, konto_id: int, dane: dict[str, Any]) -> str:
    try:
        jawne = AESGCM(klucz).decrypt(
            base64.b64decode(dane["nonce"]), base64.b64decode(dane["szyfrogram"]), _ad(konto_id)
        )
    except Exception as blad:  # noqa: BLE001 — InvalidTag, KeyError, zły base64
        raise NieprawidloweDaneError(
            "Sekretu TOTP nie da się odszyfrować (inny klucz totp_klucz albo uszkodzony wpis). "
            "CO ZROBIĆ: `eliczydlo web konto-resetuj-2fa` i ponowna rejestracja.", kod="konto.totp"
        ) from blad
    return jawne.decode("ascii")


def uri(sekret: str, login: str) -> str:
    return pyotp.TOTP(sekret).provisioning_uri(name=login, issuer_name=WYSTAWCA)


def kod_qr_svg(tekst: str) -> str:
    """Kod QR jako znacznik `<svg>` do wstawienia w stronę (bez stylu
    inline, więc mieści się w CSP `default-src 'self'`)."""
    return str(segno.make(tekst, error="m").svg_inline(scale=5, border=4))


def krok(sekret: str, kod: str, teraz: datetime, *, ostatni_krok: int) -> int | None:
    """Krok czasu, do którego pasuje `kod`, jeśli jest późniejszy niż
    `ostatni_krok`; `None`, gdy kod nie pasuje albo był już użyty."""
    kod = "".join(z for z in kod if not z.isspace())
    if len(kod) != 6 or not kod.isdigit():
        return None
    generator = pyotp.TOTP(sekret)
    biezacy = generator.timecode(teraz)
    for przesuniecie in range(-OKNO_KROKOW, OKNO_KROKOW + 1):
        kandydat = biezacy + przesuniecie
        if kandydat <= ostatni_krok:
            continue
        if hmac.compare_digest(generator.generate_otp(kandydat), kod):
            return kandydat
    return None
