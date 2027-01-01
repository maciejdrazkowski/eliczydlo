"""Passkey jako drugi składnik: rejestracja kluczem, logowanie, odmowy origin i wyzwania."""

from __future__ import annotations

import hashlib
import json
import os
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import bytes_to_base64url

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import passkey

RP_ID = "eliczydlo.example"
ORIGIN = "https://eliczydlo.example"
ZLY_ORIGIN = "https://zly.example"
UP_UV = 0x01 | 0x04
AT = 0x40


class Autentykator:
    """Tak jak przeglądarka z kluczem P-256: rejestracja w formacie `none`, logowanie
    z podpisem nad `authData || SHA-256(clientDataJSON)`. Weryfikuje prawdziwa biblioteka.
    `origin` w wywołaniu podpisuje odpowiedź dla innego pochodzenia, z tym samym kluczem."""

    def __init__(self) -> None:
        self._klucz = ec.generate_private_key(ec.SECP256R1())
        self._identyfikator = os.urandom(16)
        self._licznik = 0

    def _dane_klienta(self, typ: str, wyzwanie: str, origin: str) -> bytes:
        return json.dumps(
            {"type": typ, "challenge": wyzwanie, "origin": origin, "crossOrigin": False}
        ).encode("utf-8")

    def _cose(self) -> bytes:
        liczby = self._klucz.public_key().public_numbers()
        return cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: liczby.x.to_bytes(32, "big"), -3: liczby.y.to_bytes(32, "big")}
        )

    def rejestracja(self, wyzwanie: str, *, origin: str = ORIGIN) -> dict[str, object]:
        auth_data = (
            hashlib.sha256(RP_ID.encode()).digest()
            + bytes([UP_UV | AT])
            + struct.pack(">I", self._licznik)
            + bytes(16)
            + struct.pack(">H", len(self._identyfikator))
            + self._identyfikator
            + self._cose()
        )
        atestacja = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        identyfikator = bytes_to_base64url(self._identyfikator)
        return {
            "id": identyfikator,
            "rawId": identyfikator,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(self._dane_klienta("webauthn.create", wyzwanie, origin)),
                "attestationObject": bytes_to_base64url(atestacja),
                "transports": ["internal"],
            },
            "clientExtensionResults": {},
        }

    def logowanie(self, wyzwanie: str, *, origin: str = ORIGIN) -> dict[str, object]:
        self._licznik += 1
        dane_klienta = self._dane_klienta("webauthn.get", wyzwanie, origin)
        auth_data = (
            hashlib.sha256(RP_ID.encode()).digest() + bytes([UP_UV]) + struct.pack(">I", self._licznik)
        )
        podpis = self._klucz.sign(
            auth_data + hashlib.sha256(dane_klienta).digest(), ec.ECDSA(hashes.SHA256())
        )
        identyfikator = bytes_to_base64url(self._identyfikator)
        return {
            "id": identyfikator,
            "rawId": identyfikator,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(dane_klienta),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(podpis),
                "userHandle": None,
            },
            "clientExtensionResults": {},
        }


def _wyzwanie_rejestracji() -> str:
    _, wyzwanie = passkey.opcje_rejestracji(rp_id=RP_ID, login="kowalski", konto_id=1, istniejace=())
    return wyzwanie


def _wyzwanie_logowania(skladniki: list[passkey.SkladnikPasskey]) -> str:
    _, wyzwanie = passkey.opcje_logowania(rp_id=RP_ID, skladniki=skladniki)
    return wyzwanie


def _zarejestruj(autentykator: Autentykator) -> passkey.SkladnikPasskey:
    wyzwanie = _wyzwanie_rejestracji()
    return passkey.zweryfikuj_rejestracje(
        autentykator.rejestracja(wyzwanie), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN
    )


def test_konto_zalozone_na_starej_stronie_loguje_sie_bez_ponownej_rejestracji() -> None:
    # Zapis w bazie ma klucze starej strony: id, klucz, licznik. Odczyt z niego
    # i logowanie kluczem dają licznik o jeden wyższy, bez nowej rejestracji.
    autentykator = Autentykator()
    zapis = _zarejestruj(autentykator).dane()
    assert set(zapis) == {"id", "klucz", "licznik"}
    assert zapis["licznik"] == 0

    skladnik = passkey.z_danych(zapis)
    wyzwanie = _wyzwanie_logowania([skladnik])
    nowy_licznik = passkey.zweryfikuj_logowanie(
        autentykator.logowanie(wyzwanie), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik
    )
    assert nowy_licznik == 1


def test_sam_klucz_konczy_rejestracje_i_loguje_sie_nim() -> None:
    autentykator = Autentykator()
    skladnik = _zarejestruj(autentykator)
    assert skladnik.licznik == 0

    wyzwanie = _wyzwanie_logowania([skladnik])
    nowy_licznik = passkey.zweryfikuj_logowanie(
        autentykator.logowanie(wyzwanie), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik
    )
    assert nowy_licznik == 1


def test_rejestracja_ze_zlym_origin_odrzucona() -> None:
    wyzwanie = _wyzwanie_rejestracji()
    odpowiedz = Autentykator().rejestracja(wyzwanie, origin=ZLY_ORIGIN)
    with pytest.raises(Odmowa) as blad:
        passkey.zweryfikuj_rejestracje(odpowiedz, wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN)
    assert blad.value.kod == "konto.passkey"


def test_logowanie_ze_zlym_origin_odrzucone() -> None:
    # Ten sam klucz, który składa poprawną odpowiedź, tylko dla innego origin.
    autentykator = Autentykator()
    skladnik = _zarejestruj(autentykator)
    wyzwanie = _wyzwanie_logowania([skladnik])
    odpowiedz = autentykator.logowanie(wyzwanie, origin=ZLY_ORIGIN)
    with pytest.raises(Odmowa):
        passkey.zweryfikuj_logowanie(
            odpowiedz, wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik
        )


def test_odpowiedz_na_stare_wyzwanie_odrzucona() -> None:
    # Odpowiedź na pierwsze wyzwanie nie przechodzi, gdy sesja ma już nowe.
    autentykator = Autentykator()
    skladnik = _zarejestruj(autentykator)
    stare = _wyzwanie_logowania([skladnik])
    odpowiedz = autentykator.logowanie(stare)
    nowe = _wyzwanie_logowania([skladnik])
    assert nowe != stare
    with pytest.raises(Odmowa):
        passkey.zweryfikuj_logowanie(odpowiedz, wyzwanie=nowe, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik)


def test_powtorzona_odpowiedz_na_to_samo_wyzwanie_odrzucona() -> None:
    # Po zapisie licznika z pierwszego logowania ta sama odpowiedź ma licznik równy
    # zapisanemu, więc biblioteka ją odrzuca.
    autentykator = Autentykator()
    skladnik = _zarejestruj(autentykator)
    wyzwanie = _wyzwanie_logowania([skladnik])
    odpowiedz = autentykator.logowanie(wyzwanie)
    nowy_licznik = passkey.zweryfikuj_logowanie(
        odpowiedz, wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik
    )
    zapisany = passkey.SkladnikPasskey(
        identyfikator=skladnik.identyfikator, klucz=skladnik.klucz, licznik=nowy_licznik
    )
    with pytest.raises(Odmowa):
        passkey.zweryfikuj_logowanie(
            odpowiedz, wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=zapisany
        )


def test_podpis_innego_skladnika_konta_odrzucony() -> None:
    # Drugi klucz tego samego konta podpisuje, a sprawdzany jest pierwszy składnik.
    skladnik_a = _zarejestruj(Autentykator())
    autentykator_b = Autentykator()
    _zarejestruj(autentykator_b)
    wyzwanie = _wyzwanie_logowania([skladnik_a])
    with pytest.raises(Odmowa):
        passkey.zweryfikuj_logowanie(
            autentykator_b.logowanie(wyzwanie),
            wyzwanie=wyzwanie,
            rp_id=RP_ID,
            origin=ORIGIN,
            skladnik=skladnik_a,
        )


def test_zapis_skladnika_z_licznikiem_bool_to_blad_danych() -> None:
    with pytest.raises(ValueError):
        passkey.z_danych({"id": "abc", "klucz": "def", "licznik": True})
