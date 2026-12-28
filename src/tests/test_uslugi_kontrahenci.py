"""Testy `uslugi.kontrahenci.sprawdz_i_zapisz_cache` — sklejka
"biała lista -> cache", wołana zarówno przez
CLI jak i przez kreator faktur GUI."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})


def _mock_handler_znaleziony(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "result": {
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                }
            }
        },
    )


def _mock_handler_niezaleziony(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"result": {"subject": None}})


def test_sprawdz_i_zapisz_cache_zapisuje_gdy_znaleziony_z_adresem(conn, cfg, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_znaleziony)) as client:
        wynik = uslugi_kontrahenci.sprawdz_i_zapisz_cache(
            cfg, conn, "1111111111", date(2026, 8, 26), client=client, kontekst=kontekst
        )

    assert wynik.znaleziony is True
    assert wynik.status_vat == "Czynny"

    rekord = kontrahenci_cache.pobierz(conn, "1111111111")
    assert rekord is not None
    assert rekord.nazwa == "Gmina Testowa"
    assert rekord.adres == "ul. Urzędowa 5, 00-002 Testowo"
    assert rekord.data_zapisu == "2026-08-26"
    assert rekord.status_vat == "Czynny"


def test_sprawdzenie_na_dzien_przyszly_odmawia_przed_wykazem(conn, cfg, kontekst, monkeypatch):
    """Zegar ustawiony na 2026-10-01, sprawdzenie na 2026-10-02: wykaz nie podaje stanu na przyszłość, więc usługa
    odmawia kodem `kontrahenci.data_w_przyszlosci`, zanim zapyta wykaz, i nic nie zapisuje do cache. Przed poprawką
    usługa pytała wykaz (atrapa rzuca AssertionError), więc test pada."""
    monkeypatch.setattr(uslugi_kontrahenci, "_dzis", lambda: date(2026, 10, 1))

    def wykaz_nie_powinien_byc_pytany(*_args, **_kwargs):
        raise AssertionError("przed odmową nie wolno pytać wykazu")

    monkeypatch.setattr(uslugi_kontrahenci.bialalista, "sprawdz", wykaz_nie_powinien_byc_pytany)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.sprawdz_i_zapisz_cache(cfg, conn, "1111111111", date(2026, 10, 2), kontekst=kontekst)

    assert blad.value.kod == "kontrahenci.data_w_przyszlosci"
    assert str(blad.value).startswith("Data 2026-10-02 jest w przyszłości")
    assert kontrahenci_cache.pobierz(conn, "1111111111") is None


def test_sprawdz_i_zapisz_cache_nie_zapisuje_gdy_nieznaleziony(conn, cfg, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_niezaleziony)) as client:
        wynik = uslugi_kontrahenci.sprawdz_i_zapisz_cache(
            cfg, conn, "9999999999", date(2026, 8, 26), client=client, kontekst=kontekst
        )

    assert wynik.znaleziony is False
    assert "nie znaleziony" in wynik.ostrzezenia[0]
    assert kontrahenci_cache.pobierz(conn, "9999999999") is None


def test_sprawdz_i_zapisz_cache_domyslny_dzien_to_dzisiaj(conn, cfg, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_znaleziony)) as client:
        wynik = uslugi_kontrahenci.sprawdz_i_zapisz_cache(cfg, conn, "1111111111", client=client, kontekst=kontekst)
    assert wynik.data_sprawdzenia == date.today()


def _mock_rachunek(odpowiedz: str, request_id: str):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": odpowiedz,
                    "requestId": request_id,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def test_historia_weryfikacji_rachunku_pusta_gdy_nigdy_nie_sprawdzano(conn):
    """, „Stan pusty": „Ten rachunek nie był jeszcze
    sprawdzany na białej liście VAT" — kontrola pozytywna dla braku
    wpisów, żeby funkcja zwracająca pustą listę bez sensu nie przeszła
    tego testu przypadkiem."""
    wynik = uslugi_kontrahenci.historia_weryfikacji_rachunku(
        conn, nip="1111111111", rachunek="PL 61 1090 1014 0000 0712 1981 2874"
    )
    assert wynik == ()


def test_historia_weryfikacji_rachunku_najnowsze_pierwsze(conn, cfg, kontekst):
    """Dwa sprawdzenia tej samej pary (nip, rachunek) w różnych dniach —
    historia ma wracać najnowsze pierwsze i widzieć OBA wpisy, nie tylko
    ostatni."""
    rachunek = "PL 61 1090 1014 0000 0712 1981 2874"
    with httpx.Client(transport=_mock_rachunek("NIE", "MF-0001")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, "1111111111", rachunek,
            na_dzien=date(2026, 8, 20), client=client, kontekst=kontekst,
        )
    with httpx.Client(transport=_mock_rachunek("TAK", "MF-0002")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, "1111111111", rachunek,
            na_dzien=date(2026, 8, 27), client=client, kontekst=kontekst,
        )

    wynik = uslugi_kontrahenci.historia_weryfikacji_rachunku(
        conn, nip="1111111111", rachunek=rachunek
    )
    assert len(wynik) == 2
    assert wynik[0].data_sprawdzenia == "2026-08-27"
    assert wynik[0].przypisany is True
    assert wynik[0].request_id == "MF-0002"
    assert wynik[1].data_sprawdzenia == "2026-08-20"
    assert wynik[1].przypisany is False


def test_historia_weryfikacji_rachunku_normalizuje_numer(conn, cfg, kontekst):
    """Zapis przyjmuje numer z prefiksem `PL` i spacjami; odczyt pyta o
    numer surowy — musi trafić przez normalizację, tak jak sam zapis."""
    with httpx.Client(transport=_mock_rachunek("TAK", "MF-0003")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, "1111111111", "PL 61 1090 1014 0000 0712 1981 2874",
            na_dzien=date(2026, 8, 27), client=client, kontekst=kontekst,
        )

    wynik = uslugi_kontrahenci.historia_weryfikacji_rachunku(
        conn, nip="1111111111", rachunek="61109010140000071219812874"
    )
    assert len(wynik) == 1
    assert wynik[0].request_id == "MF-0003"


def test_historia_weryfikacji_rachunku_filtruje_po_nip(conn, cfg, kontekst):
    """Ten sam rachunek pod dwoma NIP-ami (pomyłka danych albo zmiana
    właściciela rachunku) nie może się skleić w jedną historię."""
    rachunek = "PL 61 1090 1014 0000 0712 1981 2874"
    with httpx.Client(transport=_mock_rachunek("TAK", "MF-A")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, "1111111111", rachunek,
            na_dzien=date(2026, 8, 27), client=client, kontekst=kontekst,
        )
    with httpx.Client(transport=_mock_rachunek("NIE", "MF-B")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, "2222222222", rachunek,
            na_dzien=date(2026, 8, 27), client=client, kontekst=kontekst,
        )

    wynik = uslugi_kontrahenci.historia_weryfikacji_rachunku(
        conn, nip="1111111111", rachunek=rachunek
    )
    assert len(wynik) == 1
    assert wynik[0].request_id == "MF-A"
