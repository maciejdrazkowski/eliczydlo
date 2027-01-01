"""Passkey (WebAuthn) jako drugi składnik obok TOTP.

Strona nie liczy kryptografii sama: opcje i weryfikację daje biblioteka
`webauthn`. Tutaj jest przełożenie na dane składnika zapisywane w
`drugi_skladnik.dane` (identyfikator poświadczenia, klucz publiczny COSE,
licznik podpisów) i odmowa dla użytkownika. Pochodzenie i identyfikator
strony przychodzą z sekcji `[strona]`, nigdy z nagłówków żądania.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, decode_credential_public_key
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from eliczydlo.silnik.odmowa import Odmowa

_LOG = logging.getLogger(__name__)
NAZWA_STRONY = "eLiczydło"
#: Rodzaj składnika w `drugi_skladnik`, ten sam co w bazie kont starej strony.
RODZAJ = "webauthn"


@dataclass(frozen=True, slots=True)
class SkladnikPasskey:
    """Składnik zapisany w bazie. Nie ma w nim sekretów, tylko klucz publiczny."""

    identyfikator: str
    klucz: str
    licznik: int

    def dane(self) -> dict[str, object]:
        # Klucze zgodne z zapisami już istniejącymi w bazie kont: stara strona
        # zapisuje te same, więc konto założone na niej działa bez rejestracji.
        return {"id": self.identyfikator, "klucz": self.klucz, "licznik": self.licznik}


def z_danych(dane: Mapping[str, object]) -> SkladnikPasskey:
    """Odczyt zapisu z bazy. Zły zapis to błąd danych, nie wina użytkownika."""
    identyfikator = dane.get("id")
    klucz = dane.get("klucz")
    licznik = dane.get("licznik")
    if (
        not isinstance(identyfikator, str)
        or not isinstance(klucz, str)
        or not isinstance(licznik, int)
        or isinstance(licznik, bool)
    ):
        raise ValueError("Składnik passkey w bazie ma zły zapis.")
    return SkladnikPasskey(identyfikator=identyfikator, klucz=klucz, licznik=licznik)


def _odmowa(komunikat: str) -> Odmowa:
    return Odmowa(
        kod="konto.passkey",
        komunikat=komunikat,
        co_dalej="Wybierz drugi składnik albo spróbuj ponownie z tym samym kluczem.",
    )


def opcje_rejestracji(
    *, rp_id: str, login: str, konto_id: int, istniejace: Sequence[SkladnikPasskey]
) -> tuple[dict[str, object], str]:
    """Opcje dla `navigator.credentials.create` i wyzwanie (base64url), które trzyma sesja."""
    opcje = generate_registration_options(
        rp_id=rp_id,
        rp_name=NAZWA_STRONY,
        user_name=login,
        user_id=f"eliczydlo-konto-{konto_id}".encode("ascii"),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(s.identyfikator)) for s in istniejace
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    slownik: dict[str, object] = json.loads(options_to_json(opcje))
    return slownik, bytes_to_base64url(opcje.challenge)


def zweryfikuj_rejestracje(
    odpowiedz: Mapping[str, object], *, wyzwanie: str, rp_id: str, origin: str
) -> SkladnikPasskey:
    """Nowy składnik. Zły origin, zły rp_id albo inne wyzwanie to odmowa."""
    # Wyzwanie pochodzi z sesji serwera, więc jego zły zapis to błąd programu i nie jest odmową dla osoby
    wyzwanie_bajty = base64url_to_bytes(wyzwanie)
    try:
        wynik = verify_registration_response(
            credential=dict(odpowiedz),
            expected_challenge=wyzwanie_bajty,
            expected_rp_id=rp_id,
            expected_origin=origin,
        )
    except WebAuthnException as blad:
        # Przyczyna (zły origin, rp_id, wyzwanie) idzie do dziennika, bo osoba widzi tylko odmowę
        _LOG.warning("Rejestracja passkey odrzucona przez bibliotekę webauthn", exc_info=blad)
        raise _odmowa("Rejestracja passkey odrzucona.") from blad
    return SkladnikPasskey(
        identyfikator=bytes_to_base64url(wynik.credential_id),
        klucz=bytes_to_base64url(wynik.credential_public_key),
        licznik=int(wynik.sign_count),
    )


def opcje_logowania(
    *, rp_id: str, skladniki: Sequence[SkladnikPasskey]
) -> tuple[dict[str, object], str]:
    opcje = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(s.identyfikator)) for s in skladniki
        ],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    slownik: dict[str, object] = json.loads(options_to_json(opcje))
    return slownik, bytes_to_base64url(opcje.challenge)


def identyfikator_odpowiedzi(odpowiedz: Mapping[str, object]) -> str:
    """Identyfikator poświadczenia, którym podpisano odpowiedź."""
    wartosc = odpowiedz.get("rawId") or odpowiedz.get("id")
    if not isinstance(wartosc, str) or not wartosc:
        raise _odmowa("Odpowiedź passkey bez identyfikatora poświadczenia.")
    return wartosc


def zweryfikuj_logowanie(
    odpowiedz: Mapping[str, object],
    *,
    wyzwanie: str,
    rp_id: str,
    origin: str,
    skladnik: SkladnikPasskey,
) -> int:
    """Nowy licznik podpisów. Odmowa, gdy podpis, wyzwanie, origin, rp_id albo licznik
    się nie zgadzają, a także gdy podpisał inny składnik konta."""
    if identyfikator_odpowiedzi(odpowiedz) != skladnik.identyfikator:
        raise _odmowa("Logowanie passkey odrzucone: inny składnik.")
    # Klucz z bazy i wyzwanie z sesji są danymi programu. Zły zapis klucza to błąd danych, nie wina osoby,
    # więc sprawdza się go przed podpisem i wyjątek idzie dalej zamiast zamieniać się w odmowę,
    # którą blokada konta liczy jako zły składnik
    klucz_publiczny = base64url_to_bytes(skladnik.klucz)
    try:
        decode_credential_public_key(klucz_publiczny)
    except WebAuthnException as blad:
        raise ValueError("Składnik passkey w bazie ma zły klucz publiczny.") from blad
    wyzwanie_bajty = base64url_to_bytes(wyzwanie)
    try:
        wynik = verify_authentication_response(
            credential=dict(odpowiedz),
            expected_challenge=wyzwanie_bajty,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=klucz_publiczny,
            credential_current_sign_count=skladnik.licznik,
        )
    except WebAuthnException as blad:
        # Przyczyna (zły origin, rp_id, podpis, licznik) idzie do dziennika, bo osoba widzi tylko odmowę
        _LOG.warning("Logowanie passkey odrzucone przez bibliotekę webauthn", exc_info=blad)
        raise _odmowa("Logowanie passkey odrzucone.") from blad
    return int(wynik.new_sign_count)
