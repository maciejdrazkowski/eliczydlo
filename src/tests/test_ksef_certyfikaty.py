"""Testy `ksef.certyfikaty` — wniosek o certyfikat KSeF przez API, bez sieci.

Kontrakt pochodzi z OpenAPI KSeF 2.0 (`/certificates/*`) i dokumentacji MF
(`CIRFMF/ksef-api/certyfikaty-KSeF.md`): dane DN do CSR tylko z
`/certificates/enrollments/data`, kolejność RDN według wzorca MF,
`certificateType` Authentication albo Offline, statusy 100/200/400/500/550.
Dowodem jest plik .p12 w katalogu sekretów, czytelny przez
`core.sekrety.wczytaj_certyfikat_ksef` — nie status na ekranie.
"""

from __future__ import annotations

import base64
import json
import os
import stat
from types import SimpleNamespace
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import KsefError, SekretyError
from eliczydlo.core import sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksef import auth, certyfikaty

_REF = "WNIOSEK-REF-0001"
_SERIAL = "5EF1A2B3C4D5E6F7"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Firma Testowa sp. z o.o."},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {
                    "test": {"base_url": "https://mock-ksef.test/api/v2"},
                    "demo": {"base_url": "https://mock-ksef-demo.test/api/v2"},
                },
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _dane_osoby() -> certyfikaty.DaneWniosku:
    return certyfikaty.DaneWniosku(
        nazwa_powszechna="Jan Testowy",
        kraj="PL",
        nazwisko="Testowy",
        imiona=("Jan", "Maria"),
        numer_seryjny_podmiotu="22050299991",
    )


def _dane_organizacji() -> certyfikaty.DaneWniosku:
    return certyfikaty.DaneWniosku(
        nazwa_powszechna="Firma Testowa sp. z o.o.",
        kraj="PL",
        nazwa_organizacji="Firma Testowa sp. z o.o.",
        identyfikator_organizacji="1122003017",
    )


def _tokeny() -> dict:
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    return {
        "accessToken": {"token": "ACCESS", "validUntil": future},
        "refreshToken": {"token": "REFRESH", "validUntil": future},
    }


def _atrapa_auth(limity: dict, dane: dict, wnioski: list[httpx.Request]) -> httpx.MockTransport:
    """Pełny łańcuch: auth (self-signed fallback działa tylko na `test`)
    + limit + dane do wniosku + złożenie wniosku. Zbiera żądania złożenia
    wniosku, żeby testy porównały kontrakt ciała."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "CH"})
        if path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200,
                json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "AUTHTOK"}},
            )
        if path.endswith("/auth/AUTHREF"):
            return httpx.Response(200, json={"status": {"code": 200}})
        if path.endswith("/auth/token/redeem"):
            return httpx.Response(200, json=_tokeny())
        if path.endswith("/certificates/limits"):
            return httpx.Response(200, json=limity)
        if path.endswith("/certificates/enrollments/data"):
            return httpx.Response(200, json=dane)
        if path.endswith("/certificates/enrollments"):
            wnioski.append(request)
            return httpx.Response(
                202, json={"referenceNumber": _REF, "timestamp": "2026-12-06T17:00:00Z"}
            )
        raise AssertionError(f"atrapa nie obsługuje {request.method} {path}")

    return httpx.MockTransport(handler)


def _atrapa_statusu_i_pobrania(statusy: list[dict], cert_der: bytes) -> httpx.MockTransport:
    """Kontynuacja po złożonym wniosku: statusy w kolejności + pobranie."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "CH"})
        if path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200,
                json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "AUTHTOK"}},
            )
        if path.endswith("/auth/AUTHREF"):
            return httpx.Response(200, json={"status": {"code": 200}})
        if path.endswith("/auth/token/redeem"):
            return httpx.Response(200, json=_tokeny())
        if path.endswith(f"/certificates/enrollments/{_REF}"):
            return httpx.Response(200, json=statusy.pop(0))
        if path.endswith("/certificates/retrieve"):
            return httpx.Response(
                200,
                json={
                    "certificates": [
                        {
                            "certificateSerialNumber": _SERIAL,
                            "certificateName": "licencja-test-1",
                            "certificateType": "Authentication",
                            "certificate": base64.b64encode(cert_der).decode("ascii"),
                        }
                    ]
                },
            )
        raise AssertionError(f"atrapa nie obsługuje {request.method} {path}")

    return httpx.MockTransport(handler)


def _cert_testowy(klucz, cn: str = "Test") -> bytes:
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn), x509.NameAttribute(NameOID.COUNTRY_NAME, "PL")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=365))
        .sign(klucz, hashes.SHA256())
    )
    return cert.public_bytes(Encoding.DER)


def test_dane_wniosku_mapuja_pola_i_liste_imion():
    dane = certyfikaty.DaneWniosku.z_odpowiedzi(
        {
            "commonName": "Jan Testowy",
            "countryName": "PL",
            "surname": "Testowy",
            "givenName": ["Jan", "Maria"],
            "serialNumber": "22050299991",
        }
    )
    assert dane.nazwa_powszechna == "Jan Testowy"
    assert dane.imiona == ("Jan", "Maria")
    assert dane.numer_seryjny_podmiotu == "22050299991"
    assert dane.nazwa_organizacji is None


def test_dane_wniosku_bez_commonname_odmawia():
    with pytest.raises(KsefError, match="commonName"):
        certyfikaty.DaneWniosku.z_odpowiedzi({"countryName": "PL"})


def test_csr_osoby_ma_dn_w_kolejnosci_wzorca_mf():
    klucz = certyfikaty.wygeneruj_klucz()
    der = certyfikaty.zbuduj_csr(_dane_osoby(), klucz)
    csr = x509.load_der_x509_csr(der)
    assert csr.is_signature_valid
    assert csr.public_key().public_numbers() == klucz.public_key().public_numbers()
    assert [
        (a.oid.dotted_string, str(a.value)) for a in csr.subject
    ] == [
        (NameOID.COMMON_NAME.dotted_string, "Jan Testowy"),
        (NameOID.SURNAME.dotted_string, "Testowy"),
        (NameOID.GIVEN_NAME.dotted_string, "Jan"),
        (NameOID.GIVEN_NAME.dotted_string, "Maria"),
        (NameOID.COUNTRY_NAME.dotted_string, "PL"),
        (NameOID.SERIAL_NUMBER.dotted_string, "22050299991"),
    ]


def test_csr_organizacji_niesie_pola_firmowe():
    klucz = certyfikaty.wygeneruj_klucz()
    der = certyfikaty.zbuduj_csr(_dane_organizacji(), klucz)
    csr = x509.load_der_x509_csr(der)
    pary = {(a.oid.dotted_string, str(a.value)) for a in csr.subject}
    assert (NameOID.ORGANIZATION_NAME.dotted_string, "Firma Testowa sp. z o.o.") in pary
    assert (NameOID.ORGANIZATION_IDENTIFIER.dotted_string, "1122003017") in pary
    # Atrybutów osoby fizycznej nie ma: DN musi być identyczny z danymi
    # zwróconymi przez /certificates/enrollments/data.
    assert not any(oid == NameOID.SURNAME.dotted_string for oid, _ in pary)


def test_unikalny_identyfikator_trafia_do_csr(tmp_path):
    dane = certyfikaty.DaneWniosku(
        nazwa_powszechna="Jan Testowy", kraj="PL", unikalny_identyfikator="PL-9-test"
    )
    csr = x509.load_der_x509_csr(certyfikaty.zbuduj_csr(dane, certyfikaty.wygeneruj_klucz()))
    pary = {(a.oid.dotted_string, str(a.value)) for a in csr.subject}
    assert ("2.5.4.45", "PL-9-test") in pary


def test_zloz_wniosek_wysyla_kontrakt_openapi(cfg):
    wnioski: list[httpx.Request] = []
    transport = _atrapa_auth(
        {"canRequest": True}, {"commonName": "Jan Testowy", "countryName": "PL"}, wnioski
    )
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    klucz = certyfikaty.wygeneruj_klucz()
    csr = certyfikaty.zbuduj_csr(_dane_osoby(), klucz)
    with httpx.Client(transport=transport) as client:
        zlozony = certyfikaty.zloz_wniosek(
            cfg, "test", sesja, "authentication", "licencja-test-1", csr, client=client
        )
    assert zlozony.numer_referencyjny == _REF
    assert len(wnioski) == 1
    cialo = json.loads(wnioski[0].read())
    assert cialo["certificateName"] == "licencja-test-1"
    assert cialo["certificateType"] == "Authentication"
    assert base64.b64decode(cialo["csr"]) == csr


def test_zloz_wniosek_typ_offline_mapuje_na_wartosc_api(cfg):
    wnioski: list[httpx.Request] = []
    transport = _atrapa_auth(
        {"canRequest": True}, {"commonName": "Firma Testowa", "countryName": "PL"}, wnioski
    )
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    with httpx.Client(transport=transport) as client:
        certyfikaty.zloz_wniosek(
            cfg, "test", sesja, "offline", "pieczec-offline", b"csr", client=client
        )
    assert json.loads(wnioski[0].read())["certificateType"] == "Offline"



def test_odrzucenie_wniosku_niesie_kod_przyczyny_ksef(cfg):
    """HTTP 400 z `exceptionDetailList` (kontrakt `ExceptionResponse`
    z OpenAPI) — kod przyczyny MF trafia do pola `kod` wyjątku, żeby
    wołający rozpoznawał odmowę po kodzie, nie po treści komunikatu."""
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments"):
            return httpx.Response(
                400,
                json={
                    "exception": {
                        "exceptionDetailList": [
                            {"exceptionCode": 30001, "exceptionDescription": "CSR odrzucony."}
                        ],
                        "referenceNumber": _REF,
                    }
                },
            )
        raise AssertionError(request.url.path)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="CSR odrzucony") as wyjatek:
            certyfikaty.zloz_wniosek(
                cfg, "test", sesja, "authentication", "licencja-test-1", b"csr", client=client
            )
    assert wyjatek.value.kod == "ksef.certyfikat_wniosek_odrzucony_30001"


def test_zla_nazwa_odmawia_przed_siecia(cfg):
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"walidacja musiała odmówić przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="5 do 100"):
            certyfikaty.zloz_wniosek(cfg, "test", sesja, "authentication", "abc", b"x", client=client)
        with pytest.raises(KsefError, match="litery"):
            certyfikaty.zloz_wniosek(cfg, "test", sesja, "authentication", "zła nazwa!", b"x", client=client)


def test_typ_nieznany_odmawia():
    with pytest.raises(KsefError, match="Nieznany typ"):
        certyfikaty._wartosc_api("kwalifikowany")


def test_czekaj_na_wystawienie_od_100_do_200(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    klucz = certyfikaty.wygeneruj_klucz()
    statusy = [
        {"requestDate": "2026-12-06T17:00:00Z", "status": {"code": 100, "description": "Wniosek przyjęty do realizacji"}},
        {"requestDate": "2026-12-06T17:00:00Z", "status": {"code": 100, "description": "Wniosek przyjęty do realizacji"}},
        {
            "requestDate": "2026-12-06T17:00:00Z",
            "status": {"code": 200, "description": "Wniosek obsłużony (certyfikat wygenerowany)"},
            "certificateSerialNumber": _SERIAL,
        },
    ]
    with httpx.Client(transport=_atrapa_statusu_i_pobrania(statusy, _cert_testowy(klucz))) as client:
        assert certyfikaty.czekaj_na_wystawienie(cfg, "test", sesja, _REF, client=client) == _SERIAL


def test_status_odrzucony_podaje_powod(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    statusy = [
        {
            "requestDate": "2026-12-06T17:00:00Z",
            "status": {
                "code": 400,
                "description": "Wniosek odrzucony",
                "details": ["Klucz publiczny został już certyfikowany przez inny podmiot."],
            },
        }
    ]
    with httpx.Client(transport=_atrapa_statusu_i_pobrania(statusy, b"x")) as client:
        with pytest.raises(KsefError, match="Klucz publiczny został już certyfikowany") as wyjatek:
            certyfikaty.czekaj_na_wystawienie(cfg, "test", sesja, _REF, client=client)
    assert wyjatek.value.kod == "ksef.certyfikat_status_odrzucony"


def test_czekanie_przekroczone_wskazuje_referencje(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty, "POLL_PROBY", 2)
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    statusy = [
        {"requestDate": "2026-12-06T17:00:00Z", "status": {"code": 100, "description": "Przyjęty"}},
        {"requestDate": "2026-12-06T17:00:00Z", "status": {"code": 100, "description": "Przyjęty"}},
    ]
    with httpx.Client(transport=_atrapa_statusu_i_pobrania(statusy + [{"requestDate": "", "status": {"code": 100, "description": ""}}], b"x")) as client:
        with pytest.raises(KsefError, match="--referencja") as wyjatek:
            certyfikaty.czekaj_na_wystawienie(cfg, "test", sesja, _REF, client=client)
    assert wyjatek.value.kod == "ksef.certyfikat_czekanie_przekroczone"


def test_pobierz_certyfikat_zwraca_der_i_nazwe(cfg):
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    klucz = certyfikaty.wygeneruj_klucz()
    der = _cert_testowy(klucz, cn="Jan Testowy")
    with httpx.Client(transport=_atrapa_statusu_i_pobrania([], der)) as client:
        pobrany = certyfikaty.pobierz_certyfikat(cfg, "test", sesja, _SERIAL, client=client)
    assert pobrany.der == der
    assert pobrany.nazwa_wlasna == "licencja-test-1"


def test_pobierz_certyfikat_bez_naszego_numeru_odmawia(cfg):
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    klucz = certyfikaty.wygeneruj_klucz()
    der = _cert_testowy(klucz)
    transport = _atrapa_statusu_i_pobrania([], der)

    def handler_z_blednym_numerem(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/retrieve"):
            return httpx.Response(
                200,
                json={"certificates": [{"certificateSerialNumber": "0000000000000000", "certificate": base64.b64encode(der).decode(), "certificateName": "x", "certificateType": "Authentication"}]},
            )
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler_z_blednym_numerem)) as client:
        with pytest.raises(KsefError, match=_SERIAL):
            certyfikaty.pobierz_certyfikat(cfg, "test", sesja, _SERIAL, client=client)


def test_zapisz_p12_ksef_da_sie_wczytac_i_ma_prawa_wlasciciela(cfg, tmp_path):
    klucz = certyfikaty.wygeneruj_klucz()
    der = _cert_testowy(klucz)
    ostrzezenia = sekrety.zapisz_p12_ksef(cfg, "ksef-test.p12", cert_der=der, klucz=klucz, srodowisko="test")
    assert ostrzezenia == ()
    plik = sekrety.sciezka_sekretu(cfg, "ksef-test.p12")
    assert plik.is_file()
    assert stat.S_IMODE(plik.stat().st_mode) == 0o600
    wczytany = sekrety.wczytaj_certyfikat_ksef(cfg, "test")
    assert wczytany is not None
    assert wczytany.cert_pem.startswith("-----BEGIN CERTIFICATE-----")
    assert wczytany.klucz.public_key().public_numbers() == klucz.public_key().public_numbers()


def test_zapisz_p12_ksef_odmawia_na_zrodle_systemd(tmp_path):
    cfg_serwer = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": "1122003017"},
            "sekrety": {"zrodlo": "systemd-credentials", "katalog": str(tmp_path / "s")},
            "ksef": {"srodowisko_domyslne": "test", "srodowiska": {}},
            "harmonogram": {"system": "systemd"},
            "sciezki": {"biezace": "biezace"},
            "baza": {"migracja_przy_starcie": True},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "podatki": {"nip_pracodawcow": []},
        },
    )
    klucz = certyfikaty.wygeneruj_klucz()
    with pytest.raises(SekretyError, match="systemd-creds"):
        sekrety.zapisz_p12_ksef(
            cfg_serwer, "ksef-test.p12", cert_der=_cert_testowy(klucz), klucz=klucz, srodowisko="test"
        )


def test_zloz_i_zapisz_pelna_droga_zapisuje_p12_i_kasuje_klucz_oczekujacy(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    wnioski: list[httpx.Request] = []
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        wnioski,
    )
    csr_z_wniosku: list[bytes] = []
    klucz_atrapy = certyfikaty.wygeneruj_klucz()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/certificates/enrollments") and request.method == "POST":
            csr_z_wniosku.append(base64.b64decode(json.loads(request.read())["csr"]))
            # R102#1, C041#6: klucz leży na dysku PRZED wnioskiem i pasuje do CSR.
            sciezka_klucza = certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")
            assert sciezka_klucza.is_file()
            na_dysku = sekrety.wczytaj_klucz_pem(sciezka_klucza)
            csr = x509.load_der_x509_csr(csr_z_wniosku[-1])
            assert csr.public_key().public_numbers() == na_dysku.public_key().public_numbers()
            return transport.handler(request)
        if path.endswith(f"/certificates/enrollments/{_REF}"):
            return httpx.Response(
                200,
                json={
                    "requestDate": "2026-12-06T17:00:00Z",
                    "status": {"code": 200, "description": "Wniosek obsłużony (certyfikat wygenerowany)"},
                    "certificateSerialNumber": _SERIAL,
                },
            )
        if path.endswith("/certificates/retrieve"):
            csr = x509.load_der_x509_csr(csr_z_wniosku[0])
            cert = (
                x509.CertificateBuilder()
                .subject_name(csr.subject)
                .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Atrapa MF")]))
                .public_key(csr.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
                .not_valid_after(datetime.now(timezone.utc) + timedelta(days=365))
                .sign(klucz_atrapy, hashes.SHA256())
            )
            return httpx.Response(
                200,
                json={
                    "certificates": [
                        {
                            "certificateSerialNumber": _SERIAL,
                            "certificateName": "licencja-test-1",
                            "certificateType": "Authentication",
                            "certificate": base64.b64encode(cert.public_bytes(Encoding.DER)).decode("ascii"),
                        }
                    ]
                },
            )
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert wynik.numer_referencyjny == _REF
    assert wynik.numer_seryjny == _SERIAL
    assert wynik.sciezka_p12.is_file()
    assert wynik.nazwa == "licencja-test-1"
    # Klucz oczekujący zszedł z dysku po udanym zapisie .p12.
    assert not certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication").exists()
    assert len(wnioski) == 1
    # Plik .p12 czyta się narzędziem, które używa ksef.auth — dowód jest plikiem.
    wczytany = sekrety.wczytaj_certyfikat_ksef(cfg, "test")
    assert wczytany is not None


def test_zloz_i_zapisz_odmawia_gdy_plik_juz_jest(cfg):
    klucz = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_p12_ksef(cfg, "ksef-test.p12", cert_der=_cert_testowy(klucz), klucz=klucz, srodowisko="test")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="nie nadpisuje sekretów") as wyjatek:
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)
    assert wyjatek.value.kod == "ksef.certyfikat_plik_istnieje"


def test_kontynuacja_odmawia_gdy_p12_juz_jest_przed_siecia(cfg):
    """R102#3: kontynuacja `--referencja` zapisuje ten sam plik .p12 co nowy wniosek. Sekret, który pojawił
    się w czasie przerwanego wniosku, chroni odmowa przed siecią; bajty pliku i klucz oczekujący zostają."""
    klucz = certyfikaty.wygeneruj_klucz()
    sciezka_klucza = certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")
    sekrety.zapisz_klucz_pem(sciezka_klucza, klucz)
    sekrety.zapisz_p12_ksef(cfg, "ksef-test.p12", cert_der=_cert_testowy(klucz), klucz=klucz, srodowisko="test")
    plik_p12 = sekrety.sciezka_sekretu(cfg, "ksef-test.p12")
    bajty_przed = plik_p12.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="nie nadpisuje sekretów") as wyjatek:
            certyfikaty.zloz_i_zapisz(
                cfg, "test", "authentication", "", numer_referencyjny=_REF, client=client
            )
    assert wyjatek.value.kod == "ksef.certyfikat_plik_istnieje"
    assert plik_p12.read_bytes() == bajty_przed
    assert sciezka_klucza.is_file()


def test_zloz_i_zapisz_blad_po_zlozeniu_zostawia_klucz_i_kontynuacja_go_uzywa(cfg, monkeypatch):
    """R102#1, C041#6: przekroczone czekanie po złożonym wniosku nie kasuje klucza. Kontynuacja
    `--referencja` idzie tym samym kluczem i nie składa drugiego wniosku."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    sciezka = certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")
    csr_z_wniosku: list[bytes] = []
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        [],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            csr_z_wniosku.append(base64.b64decode(json.loads(request.read())["csr"]))
        return transport.handler(request)

    def przekroczone_czekanie(*args, **kwargs):
        raise KsefError("przekroczono czas czekania na wystawienie", kod="ksef.certyfikat_czekanie")

    czekanie_oryginalne = certyfikaty.czekaj_na_wystawienie
    monkeypatch.setattr(certyfikaty, "czekaj_na_wystawienie", przekroczone_czekanie)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="przekroczono"):
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert len(csr_z_wniosku) == 1
    klucz = sekrety.wczytaj_klucz_pem(sciezka)
    assert x509.load_der_x509_csr(csr_z_wniosku[0]).public_key().public_numbers() == klucz.public_key().public_numbers()

    # Kontynuacja z numerem referencyjnym: ten sam klucz z dysku, bez drugiego wniosku.
    monkeypatch.setattr(certyfikaty, "czekaj_na_wystawienie", czekanie_oryginalne)
    zlozenia: list[httpx.Request] = []
    transport_kont = _atrapa_statusu_i_pobrania(
        [
            {
                "requestDate": "2026-12-06T17:00:00Z",
                "status": {"code": 200, "description": "Wniosek obsłużony (certyfikat wygenerowany)"},
                "certificateSerialNumber": _SERIAL,
            }
        ],
        _cert_testowy(klucz, cn="Jan Testowy"),
    )

    def handler_kont(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        return transport_kont.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler_kont)) as client:
        wynik = certyfikaty.zloz_i_zapisz(
            cfg, "test", "authentication", "", numer_referencyjny=_REF, client=client
        )

    assert zlozenia == []
    assert wynik.sciezka_p12.is_file()
    assert not sciezka.exists()


def test_przerwany_wniosek_dokonczy_sie_bez_podawania_numeru(cfg, monkeypatch):
    """Numer referencyjny zlozonego wniosku zapisuje sie obok klucza. Po przerwaniu (odczyt statusu padl) dokonczenie
    bez `--referencja` idzie tym samym wnioskiem: nie sklada drugiego, a .p12 zapisuje sie kluczem z dysku."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        [],
    )
    zlozenia: list[httpx.Request] = []

    def przerwany(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        if request.url.path.endswith(f"/certificates/enrollments/{_REF}"):
            raise httpx.ReadTimeout("zerwane", request=request)
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(przerwany)) as client:
        with pytest.raises(httpx.ReadTimeout):
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)
    assert len(zlozenia) == 1
    assert certyfikaty._sciezka_referencji(cfg, "test", "authentication").read_text(encoding="utf-8") == _REF

    klucz = sekrety.wczytaj_klucz_pem(certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication"))
    transport_kont = _atrapa_statusu_i_pobrania(
        [
            {
                "requestDate": "2026-12-06T17:00:00Z",
                "status": {"code": 200, "description": "Wniosek obsluzony (certyfikat wygenerowany)"},
                "certificateSerialNumber": _SERIAL,
            }
        ],
        _cert_testowy(klucz, cn="Jan Testowy"),
    )

    def dokonczenie(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        return transport_kont.handler(request)

    with httpx.Client(transport=httpx.MockTransport(dokonczenie)) as client:
        wynik = certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert len(zlozenia) == 1, "dokończenie nie składa drugiego wniosku"
    assert wynik.numer_referencyjny == _REF
    assert wynik.sciezka_p12.is_file()
    assert not certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication").exists()
    assert not certyfikaty._sciezka_referencji(cfg, "test", "authentication").exists()


def test_odrzucony_status_kasuje_klucz_i_numer_nowy_wniosek_idzie_od_nowa(cfg, monkeypatch):
    """Status wniosku 400 (odrzucony przez KSeF) kasuje klucz i numer. Kolejne wywolanie skladac nowy wniosek,
    zamiast wracac do odrzuconego numeru."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        [],
    )
    zlozenia: list[httpx.Request] = []
    statusy = [{"status": {"code": 400, "description": "Odrzucony"}}]

    def odrzucony(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        if request.url.path.endswith(f"/certificates/enrollments/{_REF}"):
            return httpx.Response(200, json=statusy.pop(0))
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(odrzucony)) as client:
        with pytest.raises(KsefError) as odrzucenie:
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)
    assert odrzucenie.value.kod == "ksef.certyfikat_status_odrzucony"
    assert not certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication").exists()
    assert not certyfikaty._sciezka_referencji(cfg, "test", "authentication").exists()

    def przerwany(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        if request.url.path.endswith(f"/certificates/enrollments/{_REF}"):
            raise httpx.ReadTimeout("zerwane", request=request)
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(przerwany)) as client:
        with pytest.raises(httpx.ReadTimeout):
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)
    assert len(zlozenia) == 2, "po odrzuceniu składa się nowy wniosek, nie wraca do starego numeru"


def test_nowy_wniosek_przy_kluczu_oczekujacym_odmawia_przed_siecia(cfg):
    """R102#2: drugi nowy wniosek nie nadpisuje klucza czekającego wniosku i nie zużywa limitu."""
    klucz = certyfikaty.wygeneruj_klucz()
    sciezka = certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")
    sekrety.zapisz_klucz_pem(sciezka, klucz)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="--referencja") as wyjatek:
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert wyjatek.value.kod == "ksef.certyfikat_klucz_oczekujacy_istnieje"
    zachowany = sekrety.wczytaj_klucz_pem(sciezka)
    assert zachowany.public_key().public_numbers() == klucz.public_key().public_numbers()


def test_odrzucony_przez_ksef_wniosek_kasuje_klucz_oczekujacy(cfg, monkeypatch):
    """Odrzucenie POST-a (4xx) znaczy, że wniosek nie powstał: klucz nie czeka na wystawienie i nie
    blokuje następnej próby."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    sciezka = certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        [],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            return httpx.Response(400, json={"exception": {"exceptionDetailList": []}})
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError):
            certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert not sciezka.exists()


def test_zloz_i_zapisz_odmawia_na_zrodle_systemd_przed_siecia(tmp_path):
    """Serwer (sekrety w systemd-credentials) nie składa wniosku: odmowa pada przed uwierzytelnieniem.

    MUTACJA-DOWOD: bez warunku na początku `zloz_i_zapisz` atrapa sieci zgłasza AssertionError."""
    cfg_serwer = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": "1122003017"},
            "sekrety": {"zrodlo": "systemd-credentials", "katalog": str(tmp_path / "s")},
            "ksef": {"srodowisko_domyslne": "test", "srodowiska": {}},
            "harmonogram": {"system": "systemd"},
            "sciezki": {"biezace": "biezace"},
            "baza": {"migracja_przy_starcie": True},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "podatki": {"nip_pracodawcow": []},
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="systemd-credentials") as wyjatek:
            certyfikaty.zloz_i_zapisz(cfg_serwer, "test", "authentication", "licencja-test-1", client=client)
    assert wyjatek.value.kod == "ksef.certyfikat_sekrety_systemd"


def test_zloz_i_zapisz_odmawia_produkcji(cfg):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="Produkcja"):
            certyfikaty.zloz_i_zapisz(cfg, "prod", "authentication", "licencja-test-1", client=client)


def test_kontynuacja_referencja_uzywa_klucza_oczekujacego(cfg, monkeypatch):
    """Przerwany bieg (klucz zapisany, wniosek złożony): dokończenie NIE
    składa nowego wniosku, pisze .p12 kluczem z dysku i kasuje plik klucza."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    klucz = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_klucz_pem(certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication"), klucz)

    zlozenia = 0
    transport = _atrapa_statusu_i_pobrania(
        [
            {
                "requestDate": "2026-12-06T17:00:00Z",
                "status": {"code": 200, "description": "Wniosek obsłużony (certyfikat wygenerowany)"},
                "certificateSerialNumber": _SERIAL,
            }
        ],
        _cert_testowy(klucz, cn="Jan Testowy"),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal zlozenia
        if request.url.path.endswith("/certificates/enrollments"):
            zlozenia += 1
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = certyfikaty.zloz_i_zapisz(
            cfg, "test", "authentication", "", numer_referencyjny=_REF, client=client
        )

    assert zlozenia == 0
    assert wynik.sciezka_p12.is_file()
    assert wynik.nazwa == "licencja-test-1"
    wczytany = sekrety.wczytaj_certyfikat_ksef(cfg, "test")
    assert wczytany is not None
    assert wczytany.klucz.public_key().public_numbers() == klucz.public_key().public_numbers()
    assert not certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication").exists()


def test_kontynuacja_bez_klucza_oczekujacego_odmawia(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match="klucza") as wyjatek:
            certyfikaty.zloz_i_zapisz(
                cfg, "test", "authentication", "", numer_referencyjny=_REF, client=client
            )
    assert wyjatek.value.kod == "ksef.certyfikat_klucz_oczekujacy_brak"


def test_429_na_limity_ponawia_sie(cfg, monkeypatch):
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

    sesja = SesjaKSeF(
        access_token=TokenSesyjny(token="A", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
        refresh_token=TokenSesyjny(token="R", wazny_do=datetime.now(timezone.utc) + timedelta(minutes=5)),
    )
    proby = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/limits"):
            proby["n"] += 1
            if proby["n"] == 1:
                return httpx.Response(429, headers={"Retry-After": "1"}, json={})
            return httpx.Response(200, json={"canRequest": True})
        raise AssertionError(request.url.path)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        limity = certyfikaty.limity(cfg, "test", sesja, client=client)
    assert limity["canRequest"] is True
    assert proby["n"] == 2


def test_nazwa_pliku_p12_rozdziela_typy():
    assert certyfikaty.nazwa_pliku_p12("demo", "authentication") == "ksef-demo.p12"
    assert certyfikaty.nazwa_pliku_p12("demo", "offline") == "ksef-offline-demo.p12"


def test_osierocony_ref_bez_klucza_nie_wraca_do_starego_numeru(cfg, monkeypatch):
    """Numer z `.ref` liczy się tylko razem z kluczem. Sam `.ref` (klucz zniknął, np. przerwane kasowanie)
    jest osierocony: plik znika, a wniosek składa się od nowa, zamiast wracać do numeru, którego klucz już nie pasuje."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    klucz = certyfikaty.wygeneruj_klucz()
    cert_der = _cert_testowy(klucz, cn="Jan Testowy")
    # Flow generuje klucz sam: ten sam klucz musi trafić do certyfikatu, inaczej pkcs12 nie złoży pary.
    monkeypatch.setattr(certyfikaty, "wygeneruj_klucz", lambda: klucz)
    monkeypatch.setattr(certyfikaty, "czekaj_na_wystawienie", lambda *a, **k: _SERIAL)
    monkeypatch.setattr(
        certyfikaty, "pobierz_certyfikat", lambda *a, **k: SimpleNamespace(der=cert_der, nazwa_wlasna=None)
    )
    sciezka_ref = certyfikaty._sciezka_referencji(cfg, "test", "authentication")
    sciezka_ref.parent.mkdir(parents=True, exist_ok=True)
    sciezka_ref.write_text("STARY-REF-BEZ-KLUCZA", encoding="utf-8")
    transport = _atrapa_auth(
        {"canRequest": True, "enrollment": {"limit": 3, "remaining": 2}, "certificate": {"limit": 2, "remaining": 1}},
        {"commonName": "Jan Testowy", "countryName": "PL", "surname": "Testowy", "givenName": ["Jan"], "serialNumber": "22050299991"},
        [],
    )
    zlozenia: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certificates/enrollments") and request.method == "POST":
            zlozenia.append(request)
        return transport.handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = certyfikaty.zloz_i_zapisz(cfg, "test", "authentication", "licencja-test-1", client=client)

    assert len(zlozenia) == 1, "osierocony .ref musi dać nowy wniosek, a nie kontynuację starego numeru"
    assert wynik.numer_referencyjny == _REF
    assert not sciezka_ref.exists()


_HASLO_DEMO = "haslo-testowe-demo"


def _odnow_demo_p12(cfg, monkeypatch) -> tuple[bytes, bytes]:
    """Na demo leży `ksef-demo.p12` z bajtami A, a wniosek `authentication` zwraca certyfikat B.
    Hasło do plików demo jest w `secrets.toml`. Zwraca bajty A sprzed odnowienia i bajty pliku po nim."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    klucz_a = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_p12_ksef(
        cfg, "ksef-demo.p12", cert_der=_cert_testowy(klucz_a, cn="Stary"), klucz=klucz_a, srodowisko="demo"
    )
    plik_p12 = sekrety.sciezka_sekretu(cfg, "ksef-demo.p12")
    bajty_a = plik_p12.read_bytes()
    plik_sekretow = sekrety.sciezka_sekretu(cfg, "secrets.toml")
    plik_sekretow.parent.mkdir(parents=True, exist_ok=True)
    plik_sekretow.write_text(f'[ksef]\nhaslo_p12_demo = "{_HASLO_DEMO}"\n', encoding="utf-8")

    klucz_b = certyfikaty.wygeneruj_klucz()
    cert_b = _cert_testowy(klucz_b, cn="Nowy")
    monkeypatch.setattr(certyfikaty, "uwierzytelnij", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(certyfikaty, "limity", lambda *a, **k: {"canRequest": True})
    monkeypatch.setattr(certyfikaty, "dane_do_wniosku", lambda *a, **k: _dane_osoby())
    monkeypatch.setattr(certyfikaty, "wygeneruj_klucz", lambda: klucz_b)
    monkeypatch.setattr(certyfikaty, "zloz_wniosek", lambda *a, **k: SimpleNamespace(numer_referencyjny=_REF))
    monkeypatch.setattr(certyfikaty, "czekaj_na_wystawienie", lambda *a, **k: _SERIAL)
    monkeypatch.setattr(
        certyfikaty, "pobierz_certyfikat", lambda *a, **k: SimpleNamespace(der=cert_b, nazwa_wlasna=None)
    )
    certyfikaty.zloz_i_zapisz(cfg, "demo", "authentication", "licencja-test-1")
    return bajty_a, plik_p12.read_bytes()


def test_demo_z_istniejacym_p12_odnawia_i_zostawia_kopie(cfg, monkeypatch):
    """Istniejący `ksef-demo.p12` nie blokuje wniosku `authentication` na demo, bo logowanie idzie tym
    plikiem. Po pobraniu certyfikatu B plik ma B, a bajty A zostają obok w kopii `.poprzedni-<data>`
    z prawami 0600. Przed poprawką wniosek odmawia kodem `ksef.certyfikat_plik_istnieje`."""
    bajty_a, po_odnowieniu = _odnow_demo_p12(cfg, monkeypatch)
    kopie = list(sekrety.sciezka_sekretu(cfg, "ksef-demo.p12").parent.glob("ksef-demo.p12.poprzedni-*"))
    assert len(kopie) == 1
    assert kopie[0].read_bytes() == bajty_a
    assert stat.S_IMODE(kopie[0].stat().st_mode) == 0o600
    cert_po = pkcs12.load_key_and_certificates(po_odnowieniu, _HASLO_DEMO.encode())[1]
    assert cert_po.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "Nowy"


def test_odnowione_p12_wczytuje_sie_haslem_z_secrets(cfg, monkeypatch):
    """Odnowiony plik idzie pod hasłem z `secrets.toml`, tym samym, którym czyta go `core.sekrety`.
    Certyfikat ma się wczytać, bo logowanie na demo korzysta z tego pliku."""
    _odnow_demo_p12(cfg, monkeypatch)
    assert sekrety.wczytaj_certyfikat_ksef(cfg, "demo") is not None


def test_kontynuacja_bez_klucza_nazywa_oba_pliki(cfg, monkeypatch):
    """Błąd kontynuacji z podanym numerem mówi, który plik brakuje i gdzie leży para (klucz i numer),
    żeby użytkownik wiedział, co usunąć albo przywrócić."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError) as wyjatek:
            certyfikaty.zloz_i_zapisz(
                cfg, "test", "authentication", "", numer_referencyjny=_REF, client=client
            )
    komunikat = str(wyjatek.value)
    assert str(certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication")) in komunikat
    assert str(certyfikaty._sciezka_referencji(cfg, "test", "authentication")) in komunikat


def test_plik_tymczasowy_klucza_ma_tryb_0600_od_utworzenia(tmp_path, monkeypatch):
    """Klucz oczekujący powstaje z trybem 0600 już w pliku tymczasowym, a nie po zapisie treści.
    Tryb z umask (zwykle 0644) przez chwilę pozwalałby innym czytać klucz."""
    klucz = certyfikaty.wygeneruj_klucz()
    tryby_przed_zamiana: list[int] = []
    prawdziwy_replace = os.replace

    def replace(src, dst, *args, **kwargs):
        tryby_przed_zamiana.append(stat.S_IMODE(os.stat(src).st_mode))
        return prawdziwy_replace(src, dst, *args, **kwargs)

    stary_umask = os.umask(0o022)
    try:
        monkeypatch.setattr(os, "replace", replace)
        sekrety.zapisz_klucz_pem(tmp_path / "klucz.pem", klucz)
    finally:
        os.umask(stary_umask)
    assert tryby_przed_zamiana == [0o600]
    assert stat.S_IMODE(os.stat(tmp_path / "klucz.pem").st_mode) == 0o600


def test_offline_na_demo_z_istniejacym_p12_odmawia_przed_siecia(cfg):
    """Odnowienie dotyczy tylko certyfikatu logowania. Certyfikat offline na demo zostaje nietknięty: istniejący plik
    blokuje wniosek przed siecią, a bajty pliku nie zmieniają się. Przed poprawką test pada tylko wtedy, gdy wyjątek
    dla `authentication` zostanie poszerzony na inne typy, więc to strażnik regresji."""
    klucz = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_p12_ksef(
        cfg, "ksef-offline-demo.p12", cert_der=_cert_testowy(klucz), klucz=klucz, srodowisko="demo"
    )
    plik = sekrety.sciezka_sekretu(cfg, "ksef-offline-demo.p12")
    bajty_przed = plik.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError) as wyjatek:
            certyfikaty.zloz_i_zapisz(cfg, "demo", "offline", "licencja-test-1", client=client)
    assert wyjatek.value.kod == "ksef.certyfikat_plik_istnieje"
    assert plik.read_bytes() == bajty_przed
    assert list(plik.parent.glob("ksef-offline-demo.p12.poprzedni-*")) == []


@pytest.mark.parametrize("przez_plik_ref", [False, True], ids=["numer_w_argumencie", "numer_z_pliku_ref"])
def test_wznowienie_logowania_na_demo_odnawia_p12_z_kopia(cfg, monkeypatch, przez_plik_ref):
    """Wniosek `authentication` na demo przerwany po złożeniu wraca z numerem referencyjnym: z argumentu albo z pliku
    `.wniosek.ref` obok klucza. Istniejący `ksef-demo.p12` nie blokuje, nie składa się drugi wniosek, stary plik
    zostaje kopią, a klucz oczekujący znika po zapisie."""
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    klucz_a = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_p12_ksef(
        cfg, "ksef-demo.p12", cert_der=_cert_testowy(klucz_a, cn="Stary"), klucz=klucz_a, srodowisko="demo"
    )
    plik = sekrety.sciezka_sekretu(cfg, "ksef-demo.p12")
    bajty_a = plik.read_bytes()
    klucz_b = certyfikaty.wygeneruj_klucz()
    sciezka_klucza = certyfikaty._sciezka_klucza_oczekujacego(cfg, "demo", "authentication")
    sekrety.zapisz_klucz_pem(sciezka_klucza, klucz_b)
    sciezka_ref = certyfikaty._sciezka_referencji(cfg, "demo", "authentication")
    if przez_plik_ref:
        sciezka_ref.write_text(_REF, encoding="utf-8")

    def nie_skladaj(*_a, **_k):
        raise AssertionError("wznowienie nie składa nowego wniosku")

    monkeypatch.setattr(certyfikaty, "zloz_wniosek", nie_skladaj)
    monkeypatch.setattr(certyfikaty, "uwierzytelnij", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(certyfikaty, "czekaj_na_wystawienie", lambda *a, **k: _SERIAL)
    cert_b = _cert_testowy(klucz_b, cn="Nowy")
    monkeypatch.setattr(
        certyfikaty, "pobierz_certyfikat", lambda *a, **k: SimpleNamespace(der=cert_b, nazwa_wlasna=None)
    )

    wynik = certyfikaty.zloz_i_zapisz(
        cfg, "demo", "authentication", "licencja-test-1",
        numer_referencyjny=None if przez_plik_ref else _REF,
    )

    assert wynik.numer_referencyjny == _REF
    kopie = list(plik.parent.glob("ksef-demo.p12.poprzedni-*"))
    assert len(kopie) == 1 and kopie[0].read_bytes() == bajty_a
    cert = pkcs12.load_key_and_certificates(plik.read_bytes(), None)[1]
    assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "Nowy"
    assert not sciezka_klucza.exists()
    assert not sciezka_ref.exists()


def test_brak_p12_na_demo_opisuje_konwersje_pem_i_haslo(cfg):
    """Aplikacja KSeF daje na demo klucz i certyfikat w PEM, a program czyta tylko `.p12`. Komunikat podaje polecenie
    łączące je w `.p12` i miejsce hasła w `secrets.toml`. Przed poprawką komunikat tego nie mówił, więc asercje pady."""
    blad = auth._brak_certyfikatu(cfg, "demo")

    assert blad.kod == "ksef.auth"
    assert "openssl pkcs12 -export" in str(blad)
    assert "haslo_p12_demo" in str(blad)


def test_podany_numer_inny_niz_zapisany_odmawia_przed_siecia_i_nie_kasuje_pary(cfg, monkeypatch):
    """Recenzja: klucz i `.ref` wniosku A czekają, a użytkownik podaje numer cudzego, odrzuconego wniosku B. Dotąd
    program szedł w kontynuację B z kluczem A, dostawał odrzucenie i kasował parę A, więc certyfikatu A nie dało się
    już użyć. Teraz odmowa przed siecią, a para zostaje na dysku.

    MUTACJA-DOWOD: usunięcie porównania z `.ref` — handler dostaje żądanie i test pada na `AssertionError`.
    """
    monkeypatch.setattr(certyfikaty.ponawianie, "_spij", lambda sekundy: None)
    klucz = certyfikaty.wygeneruj_klucz()
    sekrety.zapisz_klucz_pem(certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication"), klucz)
    sciezka_ref = certyfikaty._sciezka_referencji(cfg, "test", "authentication")
    sciezka_ref.parent.mkdir(parents=True, exist_ok=True)
    sciezka_ref.write_text(_REF, encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"odmowa musiała paść przed siecią: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError, match=_REF) as wyjatek:
            certyfikaty.zloz_i_zapisz(
                cfg, "test", "authentication", "", numer_referencyjny="CUDZY-REF-B", client=client
            )

    assert wyjatek.value.kod == "ksef.certyfikat_numer_nie_pasuje"
    assert certyfikaty._sciezka_klucza_oczekujacego(cfg, "test", "authentication").is_file()
    assert sciezka_ref.read_text(encoding="utf-8") == _REF
