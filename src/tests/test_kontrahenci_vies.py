"""Testy `kontrahenci.vies` — REST VIES bez sieci.

Odpowiedzi atrapy odtwarzają kształt `check-vat-number` z kontraktu VIES
(`swagger_publicVAT.yaml`): pola `valid`/`name`/`address`/`requestIdentifier`/
`requestDate`, odmowa usługi jako `actionSucceed: false` z `errorWrappers`,
a przy nieudanym zapytaniu HTML 404 bez JSON-a. Zasada trzech stanów jak przy rachunku na białej liście:
awaria sieci (`wazny=None` + `blad`) nie wolno jej pomylić z odpowiedzią
odmowną (`wazny=False`)."""

from __future__ import annotations

import json

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.kontrahenci import vies

# NIP firmy pytającej VIES; zapis z myślnikami, bo sprawdzamy, że program go normalizuje.
NIP_FIRMY = "123-456-78-90"


def _odpowiedz_wazna() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "valid": True,
            "name": "GOOGLE IRELAND LIMITED",
            "address": "3RD FLOOR, GORDON HOUSE, BARROW STREET, DUBLIN 4",
            "requestIdentifier": "",
            "originalVatNumber": "6388047V",
            "vatNumber": "6388047V",
            "requestDate": "2026-12-06T16:21:59.672Z",
        },
    )


def _odpowiedz_nieuznana() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "valid": False,
            "name": "",
            "address": "",
            "requestIdentifier": "",
            "originalVatNumber": "1122003017",
            "vatNumber": "1122003017",
            "requestDate": "2026-12-06T16:21:47.062Z",
        },
    )


def test_wazny_numer_ma_nazwe_i_date():
    def handler(request: httpx.Request) -> httpx.Response:
        # Pełna ścieżka jest częścią kontraktu REST VIES; pod inną VIES odpowiada 404, a nie danymi.
        assert request.url.path == "/taxation_customs/vies/rest-api/check-vat-number"
        return _odpowiedz_wazna()

    wynik = vies.sprawdz("IE6388047V", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert wynik.wazny is True
    assert wynik.kod_panstwa == "IE"
    assert wynik.vat == "6388047V"
    assert wynik.nazwa == "GOOGLE IRELAND LIMITED"
    assert wynik.data_sprawdzenia == "2026-12-06"
    assert wynik.blad is None


def test_nieuznany_numer_zostaje_odmowa_bez_nazwy():
    wynik = vies.sprawdz("PL1122003017", nip_pytajacego=NIP_FIRMY, client=_klient(lambda r: _odpowiedz_nieuznana()))

    assert wynik.wazny is False
    assert wynik.nazwa is None
    assert wynik.adres is None
    assert wynik.blad is None
    assert "NIE jest zarejestrowany" in wynik.komunikat


def test_komunikat_waznego_wymienia_numer_referencyjny():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": True,
                "name": "GOOGLE IRELAND LIMITED",
                "address": "3RD FLOOR, GORDON HOUSE",
                "requestIdentifier": "VIES-REF-123",
                "vatNumber": "6388047V",
                "requestDate": "2026-12-06T16:21:59.672Z",
            },
        )

    wynik = vies.sprawdz("IE6388047V", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert wynik.numer_referencyjny == "VIES-REF-123"
    assert "VIES-REF-123" in wynik.komunikat


def _klient(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_limit_zapytan_to_blad_nie_odmowa():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"actionSucceed": False, "errorWrappers": [{"error": "GLOBAL_MAX_CONCURRENT_REQ", "message": "limit"}]}
        )

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))
    assert wynik.wazny is None
    assert "GLOBAL_MAX_CONCURRENT_REQ" in (wynik.blad or "")


def test_nieznany_status_uslugi_to_blad():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"actionSucceed": False, "errorWrappers": [{"error": "IP_BLOCKED", "message": "blokada"}]}
        )

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))
    assert wynik.wazny is None
    assert "IP_BLOCKED" in (wynik.blad or "")


def test_html_zamiast_json_to_blad_nie_wyjatek():
    """VIES potrafi odpowiedzieć stroną HTML (404) — np. przy blokadzie
    IP po zbyt częstych zapytaniach. To NIE jest odpowiedź odmowna."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="<html>Error 404--Not Found</html>")

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))
    assert wynik.wazny is None
    assert wynik.blad is not None


def test_blad_sieci_zwraca_wynik_z_bledem():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z ec.europa.eu", request=request)

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))
    assert wynik.wazny is None
    assert "brak łączności" in (wynik.blad or "")


def test_user_error_ms_unavailable_to_blad_uslugi_a_nie_brak_rejestracji():
    """`valid: false` z `userError: MS_UNAVAILABLE` to awaria państwa członkowskiego, nie odmowa rejestracji.
    Bez tej gałęzi program pokazałby kontrahenta jako niezarejestrowanego i zablokował stawkę 0 %."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": False,
                "userError": "MS_UNAVAILABLE",
                "vatNumber": "123456789",
                "requestIdentifier": "",
                "requestDate": "2026-12-06T16:21:59.672Z",
            },
        )

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert wynik.wazny is None
    assert "MS_UNAVAILABLE" in (wynik.blad or "")
    assert "Ponów" in wynik.komunikat


@pytest.mark.parametrize(
    ("user_error", "valid", "oczekiwany"),
    [(None, False, False), ("", True, True), ("VALID", True, True), ("INVALID", False, False)],
)
def test_user_error_z_wartoscia_rejestrowa_zostawia_wynik_valid(user_error, valid, oczekiwany):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": valid,
                "userError": user_error,
                "vatNumber": "123456789",
                "requestIdentifier": "",
                "requestDate": "2026-12-06T16:21:59.672Z",
            },
        )

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert wynik.wazny is oczekiwany
    assert wynik.blad is None


def test_awaria_sieci_w_komunikacie_każe_ponowić():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    wynik = vies.sprawdz("DE123456789", nip_pytajacego=NIP_FIRMY, client=_klient(handler))
    assert "Ponów" in wynik.komunikat


@pytest.mark.parametrize(
    ("tekst", "panstwo", "numer"),
    [
        ("PL1234567890", "PL", "1234567890"),
        ("pl 123-456-7890", "PL", "1234567890"),
        ("1122003017", "PL", "1122003017"),
        ("DE123456789", "DE", "123456789"),
        ("xi/xixxxx999", "XI", "XIXXXX999"),
    ],
)
def test_rozloz_kod_vat_przyjmuje_zapisy_z_dyskusji(tekst, panstwo, numer):
    assert vies.rozloz_kod_vat(tekst) == (panstwo, numer)


@pytest.mark.parametrize("tekst", ["", "   ", "POL123456", "abc", "PL"])
def test_rozloz_kod_vat_odmawia_zlych_napisow(tekst):
    with pytest.raises(NieprawidloweDaneError):
        vies.rozloz_kod_vat(tekst)


def test_grecja_ma_kod_el_nie_gr():
    with pytest.raises(NieprawidloweDaneError):
        vies.rozloz_kod_vat("GR123456789")
    assert "EL" in vies.PANSTWA


def test_grecja_odmowa_podaje_kod_el():
    """Grecja ma w VIES kod EL, a numer z faktury greckiej zaczyna się od GR. Odmowa dla GR ma to powiedzieć wprost,
    bo sama informacja, że GR nie jest państwem UE, zostawia użytkownika bez następnego kroku.
    Dziś komunikat dla GR to ten sam ogólny tekst co dla każdego innego zbioru liter."""
    with pytest.raises(NieprawidloweDaneError, match="Grecja ma w VIES kod EL"):
        vies.rozloz_kod_vat("GR123456789")


def test_zapytanie_to_post_z_nipem_firmy_jako_pytajacym():
    wyslane: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        wyslane.append(request)
        return _odpowiedz_wazna()

    vies.sprawdz("IE6388047V", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert len(wyslane) == 1
    zapytanie = wyslane[0]
    assert zapytanie.method == "POST"
    assert zapytanie.url.path.endswith("/check-vat-number")
    assert json.loads(zapytanie.content) == {
        "countryCode": "IE",
        "vatNumber": "6388047V",
        "requesterMemberStateCode": "PL",
        "requesterNumber": "1234567890",
    }


def test_brak_nipu_firmy_odmawia_przed_zapytaniem():
    wyslane: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        wyslane.append(request)
        return _odpowiedz_wazna()

    with pytest.raises(NieprawidloweDaneError) as blad:
        vies.sprawdz("IE6388047V", nip_pytajacego="", client=_klient(handler))
    assert blad.value.kod == "kontrahenci.vies_brak_nip_firmy"
    assert wyslane == []


def test_wazny_bez_numeru_referencyjnego_ostrzega_w_komunikacie():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": True,
                "name": "GOOGLE IRELAND LIMITED",
                "address": "3RD FLOOR, GORDON HOUSE",
                "requestIdentifier": "",
                "vatNumber": "6388047V",
                "requestDate": "2026-12-06T16:21:59.672Z",
            },
        )

    wynik = vies.sprawdz("IE6388047V", nip_pytajacego=NIP_FIRMY, client=_klient(handler))

    assert wynik.numer_referencyjny is None
    assert "OSTRZEŻENIE: VIES nie nadał numeru referencyjnego" in wynik.komunikat


@pytest.mark.siec_test
def test_realny_numer_dokumentacji_vies():
    """Numer IE6388047V jest przykładem z dokumentacji VIES; bieg ma
    udowodnić, że REST odpowiada kontraktem (`valid`, `requestIdentifier`)."""
    wynik = vies.sprawdz("IE6388047V", nip_pytajacego=NIP_FIRMY)
    assert wynik.blad is None, wynik.blad
    assert wynik.wazny is True
