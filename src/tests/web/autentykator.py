"""Programowy autentykator WebAuthn do testów (passkey bez przeglądarki).

Buduje to, co zbudowałaby przeglądarka z kluczem P-256: przy rejestracji
`attestationObject` w formacie `none` z kluczem COSE, przy logowaniu
`authenticatorData` i podpis ECDSA nad `authData || SHA-256(clientDataJSON)`.
Weryfikuje to prawdziwa biblioteka `webauthn` po stronie strony.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from typing import Any

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import bytes_to_base64url

_UP_UV = 0x01 | 0x04
_AT = 0x40


class Autentykator:
    def __init__(self, rp_id: str, origin: str) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.klucz = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(16)
        self.licznik = 0

    def _klient(self, rodzaj: str, wyzwanie: str) -> bytes:
        return json.dumps(
            {"type": rodzaj, "challenge": wyzwanie, "origin": self.origin, "crossOrigin": False}
        ).encode("utf-8")

    def _cose(self) -> bytes:
        liczby = self.klucz.public_key().public_numbers()
        return cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: liczby.x.to_bytes(32, "big"), -3: liczby.y.to_bytes(32, "big")}
        )

    def rejestracja(self, opcje: dict[str, Any]) -> dict[str, Any]:
        dane_klienta = self._klient("webauthn.create", opcje["challenge"])
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([_UP_UV | _AT])
            + struct.pack(">I", self.licznik)
            + bytes(16)
            + struct.pack(">H", len(self.id))
            + self.id
            + self._cose()
        )
        atestacja = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": bytes_to_base64url(self.id),
            "rawId": bytes_to_base64url(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(dane_klienta),
                "attestationObject": bytes_to_base64url(atestacja),
                "transports": ["internal"],
            },
            "clientExtensionResults": {},
        }

    def logowanie(self, opcje: dict[str, Any], *, origin: str | None = None) -> dict[str, Any]:
        self.licznik += 1
        dane_klienta = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": opcje["challenge"],
                "origin": origin or self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest() + bytes([_UP_UV]) + struct.pack(">I", self.licznik)
        )
        podpis = self.klucz.sign(
            auth_data + hashlib.sha256(dane_klienta).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "id": bytes_to_base64url(self.id),
            "rawId": bytes_to_base64url(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(dane_klienta),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(podpis),
                "userHandle": None,
            },
            "clientExtensionResults": {},
        }
