
"""Passkey (WebAuthn) jako drugi składnik — `webauthn` (py_webauthn).

Strona nie robi własnej kryptografii: opcje i weryfikację daje biblioteka,
tu jest tylko przełożenie na dane składnika w `web.db` (identyfikator
poświadczenia, klucz publiczny COSE, licznik podpisów) i wyzwanie
trzymane w sesji po stronie serwera. Pochodzenie i identyfikator strony
pochodzą z `[web]` (`UstawieniaKont`), nie z nagłówków żądania.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError

import json
from typing import Any

from webauthn import (

    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (

    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

NAZWA_STRONY = "Księgowość kowalski.example"


def opcje_rejestracji(
    *, rp_id: str, login: str, konto_id: int, istniejace: list[dict[str, Any]]
) -> tuple[dict[str, Any], str]:
    """(opcje `navigator.credentials.create` jako JSON, wyzwanie base64url)."""
    opcje = generate_registration_options(
        rp_id=rp_id,
        rp_name=NAZWA_STRONY,
        user_name=login,
        user_id=f"eliczydlo-konto-{konto_id}".encode("ascii"),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(str(d["id"]))) for d in istniejace
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    slownik: dict[str, Any] = json.loads(options_to_json(opcje))
    return slownik, bytes_to_base64url(opcje.challenge)


def zweryfikuj_rejestracje(
    odpowiedz: dict[str, Any], *, wyzwanie: str, rp_id: str, origin: str
) -> dict[str, Any]:
    """Dane składnika `webauthn` do zapisania (bez sekretów: klucz publiczny)."""
    try:
        wynik = verify_registration_response(
            credential=odpowiedz,
            expected_challenge=base64url_to_bytes(wyzwanie),
            expected_rp_id=rp_id,
            expected_origin=origin,
        )
    except Exception as blad:  # noqa: BLE001 — każdy błąd biblioteki to odmowa
        raise NieprawidloweDaneError(f"Rejestracja passkey odrzucona: {blad}", kod="konto.passkey") from blad
    return {
        "id": bytes_to_base64url(wynik.credential_id),
        "klucz": bytes_to_base64url(wynik.credential_public_key),
        "licznik": int(wynik.sign_count),
    }


def opcje_logowania(*, rp_id: str, skladniki: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
    opcje = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(str(d["id"]))) for d in skladniki
        ],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    slownik: dict[str, Any] = json.loads(options_to_json(opcje))
    return slownik, bytes_to_base64url(opcje.challenge)


def identyfikator(odpowiedz: dict[str, Any]) -> str:
    wartosc = odpowiedz.get("rawId") or odpowiedz.get("id")
    if not isinstance(wartosc, str) or not wartosc:
        raise NieprawidloweDaneError("Odpowiedź passkey bez identyfikatora poświadczenia.", kod="konto.passkey")
    return wartosc


def zweryfikuj_logowanie(
    odpowiedz: dict[str, Any],
    *,
    wyzwanie: str,
    rp_id: str,
    origin: str,
    skladnik: dict[str, Any],
) -> int:
    """Nowy licznik podpisów; `NieprawidloweDaneError`, gdy podpis, wyzwanie,
    pochodzenie albo licznik się nie zgadzają."""
    try:
        wynik = verify_authentication_response(
            credential=odpowiedz,
            expected_challenge=base64url_to_bytes(wyzwanie),
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=base64url_to_bytes(str(skladnik["klucz"])),
            credential_current_sign_count=int(skladnik["licznik"]),
        )
    except Exception as blad:  # noqa: BLE001 — każdy błąd biblioteki to odmowa
        raise NieprawidloweDaneError(f"Logowanie passkey odrzucone: {blad}", kod="konto.passkey") from blad
    return int(wynik.new_sign_count)
