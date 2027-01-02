"""Adapter wykazu VAT: odpowiedzi HTTP zamienia na dane portu, a awarie na `BladPortu`. Transport jest atrapą."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from eliczydlo.moduly.bank.port_wykaz import PortWykazVatHttp
from eliczydlo.silnik.porty import BladPortu

_NIP = "5260250274"
_RACHUNEK = "61109010140000071219812874"
_DZIEN = date(2026, 9, 10)


def _port(odpowiedz: httpx.Response | None = None, blad: Exception | None = None) -> PortWykazVatHttp:
    def obsluga(zadanie: httpx.Request) -> httpx.Response:
        if blad is not None:
            raise blad
        assert odpowiedz is not None
        return odpowiedz

    return PortWykazVatHttp(transport=httpx.MockTransport(obsluga))


def _json(dane: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=dane)


def test_podmiot_czynny_z_rachunkiem_i_adresem_zamieszkania() -> None:
    dane = {
        "result": {
            "subject": {
                "statusVat": "Czynny",
                "name": "Dostawca testowy",
                "residenceAddress": "ul. Zamieszkania 2",
                "accountNumbers": [_RACHUNEK],
            },
            "requestId": "ZAP-1",
            "requestDateTime": "2026-09-10T10:00:00.000+02:00",
        }
    }
    wynik = _port(_json(dane)).podmiot(_NIP, _DZIEN)
    assert (wynik.znaleziono, wynik.czynny) == (True, True)
    assert (wynik.nazwa, wynik.adres) == ("Dostawca testowy", "ul. Zamieszkania 2")
    assert wynik.rachunki == (_RACHUNEK,)
    assert (wynik.id_zapytania, wynik.chwila) == ("ZAP-1", "2026-09-10T08:00:00.000Z")


def test_podmiot_bez_subject_to_nieznaleziony_a_nie_blad() -> None:
    wynik = _port(_json({"result": {"subject": None, "requestId": "ZAP-2"}})).podmiot(_NIP, _DZIEN)
    assert (wynik.znaleziono, wynik.czynny, wynik.rachunki) == (False, False, ())


def test_status_inny_niz_czynny_to_nie_czynny() -> None:
    dane = {"result": {"subject": {"statusVat": "Zwolniony", "name": "X"}}}
    assert _port(_json(dane)).podmiot(_NIP, _DZIEN).czynny is False


def test_zapytanie_niesie_date_i_nip_w_sciezce() -> None:
    zadania: list[httpx.Request] = []

    def obsluga(zadanie: httpx.Request) -> httpx.Response:
        zadania.append(zadanie)
        return _json({"result": {"subject": None}})

    PortWykazVatHttp(transport=httpx.MockTransport(obsluga)).podmiot(_NIP, _DZIEN)
    assert zadania[0].url.path == f"/api/search/nip/{_NIP}"
    assert zadania[0].url.params["date"] == "2026-09-10"


@pytest.mark.parametrize(("wartosc", "przypisany"), [("TAK", True), ("NIE", False)])
def test_rachunek_tak_albo_nie(wartosc: str, przypisany: bool) -> None:
    wynik = _port(_json({"result": {"accountAssigned": wartosc, "requestId": "ZAP-3"}})).rachunek(
        _NIP, _RACHUNEK, _DZIEN
    )
    assert (wynik.przypisany, wynik.id_zapytania) == (przypisany, "ZAP-3")


def test_rachunek_inna_wartosc_to_blad_portu() -> None:
    with pytest.raises(BladPortu):
        _port(_json({"result": {"accountAssigned": "MOZE"}})).rachunek(_NIP, _RACHUNEK, _DZIEN)


def test_brak_polaczenia_to_blad_portu() -> None:
    with pytest.raises(BladPortu):
        _port(blad=httpx.ConnectError("brak sieci")).podmiot(_NIP, _DZIEN)


def test_odpowiedz_z_bledem_http_to_blad_portu() -> None:
    with pytest.raises(BladPortu):
        _port(_json({"result": None}, status=500)).podmiot(_NIP, _DZIEN)


def test_odpowiedz_bez_result_to_blad_portu() -> None:
    with pytest.raises(BladPortu):
        _port(_json({"inne": 1})).podmiot(_NIP, _DZIEN)
