"""Testy `kontrahenci.bialalista` — zasada nadrzędna —
 weryfikacja ma OSTRZEGAĆ, nigdy BLOKOWAĆ. Trzy warianty
kontrahenta (aktywny/niezarejestrowany/nieprawidłowy NIP), zarówno
mockiem (deterministyczne, w każdym runie) jak i realnym zapytaniem
sieciowym (`siec_test`, ręcznie — `pytest -m siec_test`, "mock nie jest
dowodem" dotyczy też tego modułu)."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from eliczydlo.kontrahenci import bialalista


def _mock_transport(status_vat: str | None, znaleziony: bool = True):
    def handler(request: httpx.Request) -> httpx.Response:
        if not znaleziony:
            return httpx.Response(200, json={"result": {"subject": None, "requestId": "X"}})
        return httpx.Response(
            200,
            json={
                "result": {
                    "subject": {
                        "statusVat": status_vat,
                        "name": "Firma Testowa",
                        "workingAddress": "ul. Testowa 1, 00-001 Warszawa",
                        "accountNumbers": ["12345678901234567890123456"],
                    },
                    "requestId": "X",
                }
            },
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_kontrahent_czynny_nie_generuje_ostrzezen():
    wynik = bialalista.sprawdz(
        "1111111111", date(2026, 8, 25), client=_mock_transport("Czynny")
    )
    assert wynik.znaleziony is True
    assert wynik.status_vat == "Czynny"
    assert wynik.ostrzezenia == []


def test_kontrahent_niezarejestrowany_generuje_ostrzezenie_nie_wyjatek():
    wynik = bialalista.sprawdz(
        "1122003017", date(2026, 8, 25), client=_mock_transport("Niezarejestrowany")
    )
    assert wynik.znaleziony is True
    assert wynik.status_vat == "Niezarejestrowany"
    assert len(wynik.ostrzezenia) == 1
    assert "Niezarejestrowany" in wynik.ostrzezenia[0]
    # Kluczowe: to jest ZWYKŁY wynik, nie wyjątek — funkcja nigdy nie
    # blokuje wystawienia faktury.


def test_nip_nieznaleziony_generuje_ostrzezenie():
    wynik = bialalista.sprawdz(
        "0000000000", date(2026, 8, 25), client=_mock_transport(None, znaleziony=False)
    )
    assert wynik.znaleziony is False
    assert len(wynik.ostrzezenia) == 1
    assert "nie znaleziony" in wynik.ostrzezenia[0]


def test_sprawdzenie_nip_idzie_na_dzien_wystawienia_w_parametrze_date():
    # Ręcznie: NIP 1111111111, dzień 25.08.2026 (różny od dzisiejszego). Zapytanie idzie na /api/search/nip/<nip>
    # z parametrem date=2026-08-25. Zamiana na dzisiejszą datę albo zgubienie parametru daje błąd w tym teście.
    zapytania: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(request)
        return httpx.Response(200, json={"result": {"subject": None, "requestId": "X"}})

    bialalista.sprawdz("1111111111", date(2026, 8, 25), client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert [r.url.path for r in zapytania] == ["/api/search/nip/1111111111"]
    assert zapytania[0].url.params["date"] == "2026-08-25"


def test_blad_sieci_zwraca_wynik_z_ostrzezeniem_nie_rzuca_wyjatku():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    wynik = bialalista.sprawdz(
        "1111111111", date(2026, 8, 25), client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    assert wynik.blad is not None
    assert len(wynik.ostrzezenia) == 1
    assert "MOŻLIWE" in wynik.ostrzezenia[0]


@pytest.mark.siec_test
def test_realny_e2e_wlasny_nip_niezarejestrowany_na_biale_liste():
    """Realne zapytanie do wykazpodatnikowvat.mf.gov.pl dla naszego NIP-u
    (1122003017) — firma NIE jest zarejestrowana jako VAT czynny
    (VAT-R jeszcze niezłożony), więc oczekiwany status to cokolwiek
    innego niż 'Czynny' (typowo 'Niezarejestrowany')."""
    wynik = bialalista.sprawdz("1122003017", date.today())
    assert wynik.blad is None, f"Zapytanie do wykazpodatnikowvat.mf.gov.pl nie powiodło się: {wynik.blad}"
    assert wynik.znaleziony is True
    assert wynik.status_vat != "Czynny"
    assert len(wynik.ostrzezenia) == 1


@pytest.mark.siec_test
def test_realny_e2e_nieprawidlowy_nip_format():
    """NIP o niepoprawnej sumie kontrolnej — API ma zwrócić błąd HTTP
    (4xx) albo brak podmiotu, nigdy wyjątek z tego modułu."""
    wynik = bialalista.sprawdz("1234567890", date.today())
    assert (wynik.znaleziony is False) or (wynik.blad is not None)
