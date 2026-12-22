"""Testy `kontrahenci.vies` — REST VIES bez sieci.

Odpowiedzi atrapy odtwarzają DOKŁADNIE kształt odpowiedzi
`ec.europa.eu/taxation_customs/vies/rest-api` odczytanych w dniu pracy
(`zrodla-kontrahenci-gus-vies/`): pola `isValid`/`userError`/`name`/
`address`/`requestIdentifier`, a przy nieudanym zapytaniu HTML 404 bez
JSON-a. Zasada trzech stanów jak przy rachunku na białej liście:
awaria sieci (`wazny=None` + `blad`) nie wolno jej pomylić z odpowiedzią
odmowną (`wazny=False`)."""

from __future__ import annotations

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.kontrahenci import vies


def _odpowiedz_wazna() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "isValid": True,
            "userError": "VALID",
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
            "isValid": False,
            "userError": "INVALID",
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
        # Segment `vat` jest częścią kontraktu REST VIES; bez niego VIES odpowiada 404, a nie danymi.
        assert request.url.path == "/taxation_customs/vies/rest-api/ms/IE/vat/6388047V"
        return _odpowiedz_wazna()

    wynik = vies.sprawdz("IE6388047V", client=_klient(handler))

    assert wynik.wazny is True
    assert wynik.kod_panstwa == "IE"
    assert wynik.vat == "6388047V"
    assert wynik.nazwa == "GOOGLE IRELAND LIMITED"
    assert wynik.data_sprawdzenia == "2026-12-06"
    assert wynik.blad is None


def test_nieuznany_numer_zostaje_odmowa_bez_nazwy():
    wynik = vies.sprawdz("PL1122003017", client=_klient(lambda r: _odpowiedz_nieuznana()))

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
                "isValid": True,
                "userError": "VALID",
                "name": "GOOGLE IRELAND LIMITED",
                "address": "3RD FLOOR, GORDON HOUSE",
                "requestIdentifier": "VIES-REF-123",
                "vatNumber": "6388047V",
                "requestDate": "2026-12-06T16:21:59.672Z",
            },
        )

    wynik = vies.sprawdz("IE6388047V", client=_klient(handler))

    assert wynik.numer_referencyjny == "VIES-REF-123"
    assert "VIES-REF-123" in wynik.komunikat


def _klient(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_limit_zapytan_to_blad_nie_odmowa():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "GLOBAL_MAX_CONCURRENT_REQ"})

    wynik = vies.sprawdz("DE123456789", client=_klient(handler))
    assert wynik.wazny is None
    assert "GLOBAL_MAX_CONCURRENT_REQ" in (wynik.blad or "")


def test_nieznany_status_uslugi_to_blad():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"userError": "IP_BLOCKED"})

    wynik = vies.sprawdz("DE123456789", client=_klient(handler))
    assert wynik.wazny is None
    assert "IP_BLOCKED" in (wynik.blad or "")


def test_html_zamiast_json_to_blad_nie_wyjatek():
    """VIES potrafi odpowiedzieć stroną HTML (404) — np. przy blokadzie
    IP po zbyt częstych zapytaniach. To NIE jest odpowiedź odmowna."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="<html>Error 404--Not Found</html>")

    wynik = vies.sprawdz("DE123456789", client=_klient(handler))
    assert wynik.wazny is None
    assert wynik.blad is not None


def test_blad_sieci_zwraca_wynik_z_bledem():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z ec.europa.eu", request=request)

    wynik = vies.sprawdz("DE123456789", client=_klient(handler))
    assert wynik.wazny is None
    assert "brak łączności" in (wynik.blad or "")


def test_awaria_sieci_w_komunikacie_każe_ponowić():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    wynik = vies.sprawdz("DE123456789", client=_klient(handler))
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


@pytest.mark.siec_test
def test_realny_numer_dokumentacji_vies():
    """Numer IE6388047V jest przykładem z dokumentacji VIES; bieg ma
    udowodnić, że REST odpowiada kontraktem (`isValid`, `userError`)."""
    wynik = vies.sprawdz("IE6388047V")
    assert wynik.blad is None, wynik.blad
    assert wynik.wazny is True
