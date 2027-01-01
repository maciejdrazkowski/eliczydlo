"""Błędy passkey: zły zapis klucza w bazie to błąd danych, a odmowa biblioteki idzie do dziennika.

Dane są fikcyjne. Autentykator programowy z `tests.web`.
"""

from __future__ import annotations

import logging

import pytest
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import passkey
from tests.web.autentykator import Autentykator

RP_ID = "ksiegi.example"
ORIGIN = "https://ksiegi.example"
ZLY_ORIGIN = "https://zly.example"


def _zarejestruj(aut: Autentykator) -> passkey.SkladnikPasskey:
    opcje, wyzwanie = passkey.opcje_rejestracji(rp_id=RP_ID, login="jan.kowalski", konto_id=1, istniejace=())
    return passkey.zweryfikuj_rejestracje(aut.rejestracja(opcje), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN)


def test_zepsuty_klucz_w_bazie_to_blad_danych_a_nie_odmowa() -> None:
    # Klucz ucięty po dekodowaniu nie jest już kluczem COSE. Osoba nie popełniła błędu, więc to nie może
    # być odmowa liczona jako zły drugi składnik.
    aut = Autentykator(RP_ID, ORIGIN)
    dobry = _zarejestruj(aut)
    uciety = bytes_to_base64url(base64url_to_bytes(dobry.klucz)[:10])
    zepsuty = passkey.SkladnikPasskey(identyfikator=dobry.identyfikator, klucz=uciety, licznik=0)
    opcje, wyzwanie = passkey.opcje_logowania(rp_id=RP_ID, skladniki=[zepsuty])
    with pytest.raises(ValueError) as blad:
        passkey.zweryfikuj_logowanie(aut.logowanie(opcje), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=zepsuty)
    assert not isinstance(blad.value, Odmowa)


def test_rejestracja_odrzucona_przez_biblioteke_zapisuje_przyczyne(caplog: pytest.LogCaptureFixture) -> None:
    opcje, wyzwanie = passkey.opcje_rejestracji(rp_id=RP_ID, login="jan.kowalski", konto_id=1, istniejace=())
    odpowiedz = Autentykator(RP_ID, ZLY_ORIGIN).rejestracja(opcje)
    with caplog.at_level(logging.WARNING, logger=passkey.__name__), pytest.raises(Odmowa) as blad:
        passkey.zweryfikuj_rejestracje(odpowiedz, wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN)
    assert blad.value.komunikat == "Rejestracja passkey odrzucona."
    przyczyny = [r.exc_info[1] for r in caplog.records if r.exc_info and r.name == passkey.__name__]
    assert len(przyczyny) == 1
    assert isinstance(przyczyny[0], WebAuthnException)


def test_logowanie_odrzucone_przez_biblioteke_zapisuje_przyczyne(caplog: pytest.LogCaptureFixture) -> None:
    aut = Autentykator(RP_ID, ORIGIN)
    skladnik = _zarejestruj(aut)
    opcje, wyzwanie = passkey.opcje_logowania(rp_id=RP_ID, skladniki=[skladnik])
    odpowiedz = Autentykator(RP_ID, ZLY_ORIGIN)
    odpowiedz.klucz = aut.klucz
    odpowiedz.id = aut.id
    with caplog.at_level(logging.WARNING, logger=passkey.__name__), pytest.raises(Odmowa) as blad:
        passkey.zweryfikuj_logowanie(
            odpowiedz.logowanie(opcje), wyzwanie=wyzwanie, rp_id=RP_ID, origin=ORIGIN, skladnik=skladnik
        )
    assert blad.value.komunikat == "Logowanie passkey odrzucone."
    przyczyny = [r.exc_info[1] for r in caplog.records if r.exc_info and r.name == passkey.__name__]
    assert len(przyczyny) == 1
    assert isinstance(przyczyny[0], WebAuthnException)
