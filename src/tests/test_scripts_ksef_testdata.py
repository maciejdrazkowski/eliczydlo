"""Testy `scripts/ksef_testdata.py`: odmowa poza środowiskiem testowym i
kontrakt wywołań na atrapie transportu (`httpx.MockTransport`), bez sieci.

Bieg na żywym `api-test.ksef.mf.gov.pl` jest w `tests/test_ksef_e2e.py`
ze znacznikiem `ksef_test`. Kontrakt sprawdzony w tym pliku pochodzi z
OpenAPI KSeF API TE v2 (CIRFMF/ksef-api `open-api.json`): `/testdata/person`
przyjmuje `nip`, `pesel`, `isBailiff`, `description`, a 400 z
`exceptionCode` 30001 znaczy „już istnieje"."""

from __future__ import annotations

import base64
import importlib.util
import json
import random
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from tests.atrapy_ksef import odpowiedz_listy_sesji

#: `scripts/` celowo NIE jest pakietem (luźne narzędzia uruchamiane wprost),
#: więc ładowanie po ścieżce, nie `import`.
SCIEZKA_MODULU = Path(__file__).resolve().parent.parent / "scripts" / "ksef_testdata.py"

_BASE_TEST = "https://mock-ksef-test/api/v2"
_NABYWCA = "1122003017"
_NR_KSEF = "MOCK-20261206-ABCDEF000000-1A"


@pytest.fixture(scope="module")
def testdata() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ksef_testdata", SCIEZKA_MODULU)
    assert spec is not None and spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    # Dekoratory `dataclass` szukają modułu w `sys.modules` pod jego nazwą.
    sys.modules["ksef_testdata"] = modul
    spec.loader.exec_module(modul)
    return modul


def _cfg(tmp_path: Path, base_url_test: str = _BASE_TEST) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": _NABYWCA, "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {
                    "test": {"base_url": base_url_test},
                    "prod": {"base_url": "https://mock-ksef-prod/api/v2"},
                },
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _blad(kod: int) -> httpx.Response:
    return httpx.Response(
        400,
        json={
            "exception": {
                "exceptionDetailList": [
                    {
                        "exceptionCode": kod,
                        "exceptionDescription": "Podmiot lub uprawnienie już istnieje.",
                        "details": [],
                    }
                ],
                "serviceCode": "MOCK",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        },
    )


def _cert_mf_b64der() -> str:
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mock MF")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(klucz, hashes.SHA256())
    )
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode()


class _KSeF:
    """Atrapa api-test: kolejka odpowiedzi na `/testdata/person` (ostatnia
    się powtarza), potem pełny łańcuch uwierzytelnienia i wysyłki.
    Zapamiętuje `(metoda, ścieżka, ciało)` każdego żądania."""

    def __init__(self, odpowiedzi_person: list[httpx.Response]) -> None:
        self.odpowiedzi_person = list(odpowiedzi_person)
        self.zadania: list[tuple[str, str, object]] = []
        self.skrot_wyslanej: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sciezka = request.url.path
        cialo: object = None
        if request.method == "POST":
            try:
                cialo = json.loads(request.read())
            except ValueError:
                cialo = None  # podpisany XML, nie JSON
        self.zadania.append((request.method, sciezka, cialo))
        wazny_do = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        if sciezka == "/api/v2/testdata/person":
            if len(self.odpowiedzi_person) > 1:
                return self.odpowiedzi_person.pop(0)
            return self.odpowiedzi_person[0]
        if sciezka.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "MOCK"})
        if sciezka.endswith("/auth/xades-signature"):
            return httpx.Response(
                200,
                json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "TOK"}},
            )
        if sciezka.endswith("/auth/AUTHREF"):
            return httpx.Response(200, json={"status": {"code": 200}})
        if sciezka.endswith("/auth/token/redeem"):
            return httpx.Response(
                200,
                json={
                    "accessToken": {"token": "ACCESS", "validUntil": wazny_do},
                    "refreshToken": {"token": "REFRESH", "validUntil": wazny_do},
                },
            )
        if sciezka.endswith("/security/public-key-certificates"):
            return httpx.Response(
                200,
                json=[
                    {
                        "usage": ["SymmetricKeyEncryption"],
                        "validFrom": "2026-01-01T00:00:00Z",
                        "certificate": _cert_mf_b64der(),
                    }
                ],
            )
        if sciezka.endswith("/sessions/online"):
            return httpx.Response(200, json={"referenceNumber": "REF"})
        if sciezka.endswith("/sessions/online/REF/invoices") and request.method == "POST":
            # Skrót XML wysłanej faktury z treści POST-u: program dopasowuje numer z sesji po nim.
            self.skrot_wyslanej = json.loads(request.content)["invoiceHash"]
            return httpx.Response(200, json={})
        if sciezka.endswith("/sessions/online/REF/close"):
            return httpx.Response(200, json={})
        if sciezka.endswith("/sessions/REF/invoices"):
            return httpx.Response(200, json=odpowiedz_listy_sesji("REF", _NR_KSEF, self.skrot_wyslanej))
        if sciezka.endswith("/sessions/REF"):
            return httpx.Response(200, json={"status": {"code": 200, "description": "ok"}, "upo": {}})
        raise AssertionError(f"Nieoczekiwane zapytanie: {request.method} {sciezka}")


def _osoby(zadania) -> list[dict]:
    return [c for m, s, c in zadania if m == "POST" and s == "/api/v2/testdata/person"]


def _sciezki(zadania) -> list[str]:
    return [s for _m, s, _c in zadania]


# --- odmowa poza środowiskiem testowym ---------------------------------------


def test_odmawia_na_srodowisku_innym_niz_test(testdata):
    with pytest.raises(testdata.TestdataError, match="nie na 'prod'"):
        testdata.odmow_gdy_nie_test("prod", "https://api.ksef.mf.gov.pl/api/v2")


def test_odmawia_gdy_adres_srodowiska_test_wskazuje_host_produkcyjny(testdata, tmp_path):
    cfg = _cfg(tmp_path, base_url_test="https://api.ksef.mf.gov.pl/api/v2")
    atrapa = _KSeF([httpx.Response(200, json={})])
    with httpx.Client(transport=httpx.MockTransport(atrapa)) as http:
        with pytest.raises(testdata.TestdataError, match="api\\.ksef\\.mf\\.gov\\.pl"):
            testdata.przygotuj(cfg, http)

    assert atrapa.zadania == []


def test_main_z_adresem_produkcyjnym_konczy_sie_odmowa_bez_polaczenia(
    testdata, tmp_path, monkeypatch, capsys
):
    cfg = _cfg(tmp_path, base_url_test="https://api-demo.ksef.mf.gov.pl/api/v2")
    monkeypatch.setattr(core_config, "wczytaj", lambda *a, **k: cfg)
    atrapa = _KSeF([httpx.Response(200, json={})])
    oryginalny_klient = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **k: oryginalny_klient(transport=httpx.MockTransport(atrapa))
    )

    assert testdata.main([]) == 2

    assert atrapa.zadania == []
    assert "BLAD: TestdataError" in capsys.readouterr().err


# --- kontrakt na atrapie ------------------------------------------------------


def test_zaklada_osoby_nabywcy_i_sprzedawcy_i_wystawia_fakture(testdata, tmp_path):
    cfg = _cfg(tmp_path)
    atrapa = _KSeF([httpx.Response(200, json={})])
    teraz = datetime(2026, 12, 6, 8, 0, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(atrapa)) as http:
        faktury = testdata.przygotuj(
            cfg, http, liczba_faktur=2, rng=random.Random(7), teraz=teraz
        )

    assert [f.nr_ksef for f in faktury] == [_NR_KSEF, _NR_KSEF]
    assert [f.numer for f in faktury] == ["FV/TESTDATA-20261206080000-1", "FV/TESTDATA-20261206080000-2"]
    assert {f.nabywca_nip for f in faktury} == {_NABYWCA}
    sprzedawca = faktury[0].sprzedawca_nip
    assert len(sprzedawca) == 10 and sprzedawca != _NABYWCA

    osoby = _osoby(atrapa.zadania)
    assert [o["nip"] for o in osoby] == [_NABYWCA, sprzedawca]
    for osoba in osoby:
        assert osoba["isBailiff"] is False
        assert len(osoba["pesel"]) == 11 and osoba["pesel"].isdigit()
        assert 5 <= len(osoba["description"]) <= 256

    # Obie osoby powstają PRZED pierwszym żądaniem uwierzytelnienia...
    sciezki = _sciezki(atrapa.zadania)
    pierwsze_auth = next(i for i, s in enumerate(sciezki) if "/auth/" in s)
    assert all(s == "/api/v2/testdata/person" for s in sciezki[:pierwsze_auth])
    # ...a każda faktura idzie jednym POST-em na faktury sesji.
    assert sum(
        1 for m, s, _c in atrapa.zadania if m == "POST" and s.endswith("/sessions/online/REF/invoices")
    ) == 2
    # Uprawnienia nadaje samo `person` (Owner); osobnego wywołania nie ma.
    assert not any("permissions" in s for s in sciezki)


def test_juz_istniejaca_osoba_30001_nie_jest_bladem(testdata, tmp_path):
    cfg = _cfg(tmp_path)
    # Nabywca już istnieje (30001), sprzedawca powstaje dopiero teraz.
    atrapa = _KSeF([_blad(30001), httpx.Response(200, json={})])
    with httpx.Client(transport=httpx.MockTransport(atrapa)) as http:
        faktury = testdata.przygotuj(cfg, http, rng=random.Random(1))

    assert [f.nr_ksef for f in faktury] == [_NR_KSEF]


def test_inny_kod_bledu_na_testdata_przerywa_przed_wysylka(testdata, tmp_path):
    cfg = _cfg(tmp_path)
    atrapa = _KSeF([_blad(21405)])
    with httpx.Client(transport=httpx.MockTransport(atrapa)) as http:
        with pytest.raises(testdata.TestdataError, match="HTTP 400.*21405"):
            testdata.przygotuj(cfg, http, rng=random.Random(1))

    assert _sciezki(atrapa.zadania) == ["/api/v2/testdata/person"]


def test_losowe_nipy_i_pesele_maja_poprawne_sumy_kontrolne(testdata):
    rng = random.Random(2026)
    nipy = {testdata.losowy_nip(rng) for _ in range(50)}
    pesele = {testdata.losowy_pesel(rng) for _ in range(50)}
    assert len(nipy) == 50 and len(pesele) == 50

    for nip in nipy:
        cyfry = [int(c) for c in nip]
        assert len(nip) == 10 and nip[0] != "0"
        # Suma kontrolna NIP: wagi 6,5,7,2,3,4,5,6,7, modulo 11. Reszta 10 nie ma cyfry kontrolnej,
        # więc takiego NIP-u generator nie zwraca; wzór TNrNIP odrzuca cyfry 2 i 3 równe 0.
        kontrolna = sum(w * c for w, c in zip((6, 5, 7, 2, 3, 4, 5, 6, 7), cyfry)) % 11
        assert kontrolna != 10
        assert cyfry[9] == kontrolna
        assert re.fullmatch(r"[1-9]((\d[1-9])|([1-9]\d))\d{7}", nip)
    for pesel in pesele:
        cyfry = [int(c) for c in pesel]
        assert len(pesel) == 11
        # Suma kontrolna PESEL: wagi 1,3,7,9,1,3,7,9,1,3; 10 minus reszta modulo 10.
        assert cyfry[10] == (10 - sum(w * c for w, c in zip((1, 3, 7, 9, 1, 3, 7, 9, 1, 3), cyfry)) % 10) % 10


class _RngZKolejki:
    """Kolejne wartości `randint` z podanej listy: pozwala ułożyć losowania, które generator ma odrzucić."""

    def __init__(self, *wartosci: int) -> None:
        self._wartosci = iter(wartosci)

    def randint(self, _a: int, _b: int) -> int:
        return next(self._wartosci)


def test_losowy_nip_odrzuca_reszte_10_i_zerowe_cyfry_2_i_3(testdata):
    """Trzy losowania po dziewięć cyfr (pierwsza z 1..9, reszta 0..9), policzone ręcznie:
    - 1,0,0,0,0,0,0,0,0: suma 1*6 = 6, ale cyfry 2 i 3 są obie zerem, więc TNrNIP odrzuca.
    - 1,0,1,4,0,0,0,0,0: suma 6 + 7 + 2*4 = 21, 21 mod 11 = 10, reszta 10, odrzucone.
    - 1,0,1,5,0,0,0,0,0: suma 6 + 7 + 2*5 = 23, 23 mod 11 = 1, NIP 1015000001."""
    rng = _RngZKolejki(
        1, 0, 0, 0, 0, 0, 0, 0, 0,
        1, 0, 1, 4, 0, 0, 0, 0, 0,
        1, 0, 1, 5, 0, 0, 0, 0, 0,
    )
    assert testdata.losowy_nip(rng) == "1015000001"
