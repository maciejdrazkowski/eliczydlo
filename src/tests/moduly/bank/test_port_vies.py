"""Adapter VIES: logiczny wynik zamienia na dane portu, a komunikat o błędzie i brak wyniku na `BladPortu`.

Transport jest atrapą, więc żaden test nie łączy się z siecią.
"""

from __future__ import annotations

import json

import httpx
import pytest

from eliczydlo.moduly.bank.port_vies import PortViesHttp
from eliczydlo.silnik.porty import BladPortu, OdpowiedzVies


def _port(dane: object, zapytania: list[dict[str, object]] | None = None) -> PortViesHttp:
    def obsluga(zadanie: httpx.Request) -> httpx.Response:
        if zapytania is not None:
            zapytania.append(json.loads(zadanie.content))
        return httpx.Response(200, json=dane)

    return PortViesHttp(transport=httpx.MockTransport(obsluga))


def test_wazny_numer_z_nazwa_i_identyfikatorem() -> None:
    dane = {"actionSucceed": True, "valid": True, "name": "Kontrahent", "address": "Berlin", "requestIdentifier": "V-1"}
    wynik = _port(dane).sprawdz("DE", "123456789", "1234563218")
    assert wynik == OdpowiedzVies(wazny=True, nazwa="Kontrahent", adres="Berlin", id_zapytania="V-1")


def test_niewazny_numer_to_wazny_false() -> None:
    wynik = _port({"valid": False}).sprawdz("DE", "123456789", "1234563218")
    assert wynik.wazny is False


def test_komunikat_o_bledzie_to_blad_portu_a_nie_niewazny() -> None:
    with pytest.raises(BladPortu):
        _port({"valid": False, "userError": "MS_UNAVAILABLE"}).sprawdz("DE", "123456789", "1234563218")


def test_nieudana_akcja_to_blad_portu() -> None:
    with pytest.raises(BladPortu):
        _port({"actionSucceed": False, "valid": False}).sprawdz("DE", "123456789", "1234563218")


def test_valid_tekstowy_nie_jest_logicznym_wynikiem() -> None:
    with pytest.raises(BladPortu):
        _port({"valid": "VALID"}).sprawdz("DE", "123456789", "1234563218")


def test_zapytanie_niesie_kraj_numer_i_nip_zglaszajacego() -> None:
    zapytania: list[dict[str, object]] = []
    _port({"valid": True}, zapytania).sprawdz("DE", "123456789", "1234563218")
    assert zapytania == [
        {
            "countryCode": "DE",
            "vatNumber": "123456789",
            "requesterMemberStateCode": "PL",
            "requesterNumber": "1234563218",
        }
    ]


def test_brak_polaczenia_to_blad_portu() -> None:
    def obsluga(zadanie: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("brak sieci")

    with pytest.raises(BladPortu):
        PortViesHttp(transport=httpx.MockTransport(obsluga)).sprawdz("DE", "123456789", "1234563218")
