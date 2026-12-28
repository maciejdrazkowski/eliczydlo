"""Ponawianie wywołań KSeF po HTTP 429 (`ksef.ponawianie`) i jego użycie
w `auth`, `pull`, `wyslij` i `rozstrzygnij`.

Wszystko na atrapie transportu (`httpx.MockTransport`), zegar i sen
podstawione: żaden test nie śpi i nie dotyka sieci. Dowód, że samo
czekanie nie jest dowodem, że KSeF coś przyjął, to `ksef.proba` i
`ksef.rozstrzygnij`, nie ten plik."""

from __future__ import annotations

import base64
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from eliczydlo.core import config, db
from eliczydlo.ksef import auth
from eliczydlo.ksef import ponawianie
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny

_BASE = "https://mock-ksef-test/api/v2"
_TERAZ = datetime(2026, 12, 6, 6, 0, 0, tzinfo=timezone.utc)
_SCIEZKA_POBRANIA = "/invoices/ksef/{ksefNumber}"

def _429(retry_after: str | None = "30") -> httpx.Response:
    naglowki = {"Retry-After": retry_after} if retry_after is not None else {}
    return httpx.Response(
        429,
        headers=naglowki,
        json={"status": {"code": 429, "description": "Too Many Requests"}},
    )

class _Atrapa:
    """Transport z kolejką odpowiedzi; gdy kolejka się skończy, ostatnia
    odpowiedź powtarza się. Zapamiętuje każde żądanie."""

    def __init__(self, odpowiedzi: list[httpx.Response]) -> None:
        self.odpowiedzi = list(odpowiedzi)
        self.zadania: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.zadania.append(request)
        if len(self.odpowiedzi) > 1:
            return self.odpowiedzi.pop(0)
        return self.odpowiedzi[0]

def _klient(atrapa) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(atrapa))

def _pobierz(http: httpx.Client, **kwargs) -> httpx.Response:
    """Jedno bezpieczne wywołanie (GET faktury po numerze KSeF)."""
    return ponawianie.wywolaj_z_ponowieniem(
        lambda: http.get(f"{_BASE}/invoices/ksef/X"),
        metoda="GET",
        sciezka=_SCIEZKA_POBRANIA,
        **kwargs,
    )

@pytest.fixture
def zegar_i_sen(monkeypatch) -> list[float]:
    """Zwraca listę, do której trafia każdy czas czekania; zegar stoi."""
    sny: list[float] = []
    monkeypatch.setattr(ponawianie, "_spij", sny.append)
    monkeypatch.setattr(ponawianie, "_teraz", lambda: _TERAZ)
    return sny

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()

def _wpisy_ponowien(conn: sqlite3.Connection) -> list[dict]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ksef_ponowienie' ORDER BY id"
    ).fetchall()
    return [json.loads(w["dane_po"]) for w in wiersze]

@pytest.fixture
def sesja() -> SesjaKSeF:
    wazny_do = _TERAZ + timedelta(hours=1)
    return SesjaKSeF(
        access_token=TokenSesyjny(token="T", wazny_do=wazny_do),
        refresh_token=TokenSesyjny(token="R", wazny_do=wazny_do),
    )

# --- samo czytanie nagłówka --------------------------------------------------

@pytest.mark.parametrize(
    "naglowek, oczekiwane",
    [
        ("30", 30.0),
        ("0", 0.0),
        (None, None),
        ("", None),
        ("-5", None),
        ("30.5", None),
        ("Thu, 01 Jan 1970 00:00:00 GMT", 0.0),
        ("Sun, 06 Dec 2026 06:00:30 GMT", 30.0),
        ("Sun, 06 Dec 2026 06:01:00", 60.0),
        ("za dlugo", None),
    ],
)
def test_czas_retry_after_czyta_sekundy_date_http_i_odrzuca_nieczytelne(naglowek, oczekiwane):
    assert ponawianie.czas_retry_after(naglowek, _TERAZ) == oczekiwane

# --- wspólne miejsce ponawiania ----------------------------------------------

def test_429_z_retry_after_czeka_podany_czas_i_ponawia(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("7"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert len(atrapa.zadania) == 2
    assert zegar_i_sen == [7.0]
    assert _wpisy_ponowien(conn) == [
        {
            "metoda": "GET",
            "sciezka": _SCIEZKA_POBRANIA,
            "proba": 1,
            "czekanie_s": 7.0,
            "zrodlo_czasu": "Retry-After",
            "retry_after": "7",
        }
    ]

def test_kazde_kolejne_429_czeka_wg_swojego_retry_after_i_zostawia_slad(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("30"), _429("45"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 200
    assert len(atrapa.zadania) == 3
    assert zegar_i_sen == [30.0, 45.0]
    wpisy = _wpisy_ponowien(conn)
    assert [w["proba"] for w in wpisy] == [1, 2]
    assert [w["retry_after"] for w in wpisy] == ["30", "45"]

def test_wyczerpanie_limitu_prob_daje_odmowe_z_komunikatem(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("10")])
    with _klient(atrapa) as http:
        with pytest.raises(
            RuntimeError, match=r"HTTP 429 po 5 ponowieniach \(50 s .*limit 5 ponowień i 120 s"
        ):
            _pobierz(http, conn=conn, wyjatek=lambda _r, msg: RuntimeError(msg))

    # Pierwsze wywołanie i 5 ponowień; łącznie 50 s czekania.
    assert len(atrapa.zadania) == 6
    assert zegar_i_sen == [10.0] * 5

def test_limit_lacznego_czasu_zatrzymuje_czekanie_zanim_przekroczy(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("50"), _429("50"), _429("30"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        with pytest.raises(
            RuntimeError, match=r"HTTP 429 po 2 ponowieniach \(100 s .*limit 5 ponowień i 120 s"
        ):
            _pobierz(http, conn=conn, wyjatek=lambda _r, msg: RuntimeError(msg))

    # Trzecie czekanie dałoby 130 s, więc nie odbyło się: 2 ponowienia, 3 żądania.
    assert len(atrapa.zadania) == 3
    assert zegar_i_sen == [50.0, 50.0]

def test_wywolanie_spoza_listy_bezpiecznych_nie_jest_ponawiane(zegar_i_sen, conn):
    """POST faktury w sesji: 429 z `Retry-After` wraca jak każda inna
    odpowiedź, bez czekania, bez ponowienia i bez wpisu do dziennika."""
    atrapa = _Atrapa([_429("7"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(f"{_BASE}/sessions/online/REF/invoices"),
            metoda="POST",
            sciezka="/sessions/online/{referenceNumber}/invoices",
            wyjatek=lambda _r, msg: RuntimeError(msg),
            conn=conn,
        )

    assert r.status_code == 429
    assert len(atrapa.zadania) == 1
    assert zegar_i_sen == []
    assert _wpisy_ponowien(conn) == []

def test_bez_fabryki_wyjatku_wyczerpany_limit_wraca_odpowiedzia_429(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("10")])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 429
    assert len(atrapa.zadania) == 6
    assert len(_wpisy_ponowien(conn)) == 5

def test_429_bez_retry_after_czeka_odstep_domyslny_i_zapisuje_to(zegar_i_sen, conn):
    atrapa = _Atrapa([_429(None), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 200
    assert zegar_i_sen == [5.0]
    wpis = _wpisy_ponowien(conn)[0]
    assert wpis["zrodlo_czasu"] == "domyslny"
    assert wpis["retry_after"] is None

def test_retry_after_jako_data_http_czeka_do_tej_daty(zegar_i_sen, conn):
    atrapa = _Atrapa([_429("Sun, 06 Dec 2026 06:01:00 GMT"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 200
    assert zegar_i_sen == [60.0]

def test_odpowiedz_inna_niz_429_nie_ponawia(zegar_i_sen, conn):
    atrapa = _Atrapa([httpx.Response(500, text="awaria"), httpx.Response(200, json={"ok": True})])
    with _klient(atrapa) as http:
        r = _pobierz(http, conn=conn)

    assert r.status_code == 500
    assert len(atrapa.zadania) == 1
    assert zegar_i_sen == []
    assert _wpisy_ponowien(conn) == []

# --- uwierzytelnienie --------------------------------------------------------

CONFIG_TOML = """
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "test"
nip = "1122003017"
regon = "0"
pkd = "0"

[dzialalnosc]
data_rozpoczecia = 2026-07-14
pierwsza_sprzedaz_wystawiona = false
model_sprzedazy = "B2B_B2G"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"

[sekrety]
zrodlo = 'dpapi'
katalog = "C:\\\\brak-takiego-katalogu-testy"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://mock-ksef-test/api/v2"

[ksef.srodowiska.prod]
base_url = "https://mock-ksef-prod/api/v2"
"""

@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    return config.wczytaj(tmp_path)

class _LancuchAuth:
    """Łańcuch challenge -> xades-signature -> status -> redeem; pierwsze
    `liczba_429` wywołań `/auth/challenge` dostaje 429 z `Retry-After`."""

    def __init__(self, liczba_429: int, retry_after: str) -> None:
        self.pozostale_429 = liczba_429
        self.retry_after = retry_after
        self.sciezki: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sciezka = request.url.path
        self.sciezki.append(sciezka)
        wazny_do = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        if sciezka.endswith("/auth/challenge"):
            if self.pozostale_429 > 0:
                self.pozostale_429 -= 1
                return _429(self.retry_after)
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
        raise AssertionError(f"Nieoczekiwane zapytanie: {request.method} {sciezka}")

def test_uwierzytelnienie_czeka_na_429_na_challenge_i_dochodzi_do_tokenu(cfg, zegar_i_sen, conn):
    atrapa = _LancuchAuth(liczba_429=1, retry_after="3")
    with _klient(atrapa) as http:
        sesja = auth.uwierzytelnij(cfg, srodowisko="test", client=http, conn=conn)

    assert sesja.access_token.token == "ACCESS"
    assert atrapa.sciezki.count("/api/v2/auth/challenge") == 2
    assert zegar_i_sen == [3.0]
    assert [w["sciezka"] for w in _wpisy_ponowien(conn)] == ["/auth/challenge"]

def test_uwierzytelnienie_po_wyczerpaniu_prob_rzuca_blad_z_komunikatem_o_limenicie(
    cfg, zegar_i_sen, conn
):
    atrapa = _LancuchAuth(liczba_429=99, retry_after="10")
    with _klient(atrapa) as http:
        with pytest.raises(
            auth.KsefError, match=r"/auth/challenge.*HTTP 429 po 5 ponowieniach \(50 s"
        ):
            auth.uwierzytelnij(cfg, srodowisko="test", client=http, conn=conn)

    assert atrapa.sciezki.count("/api/v2/auth/challenge") == 6
    assert len(_wpisy_ponowien(conn)) == 5

# --- pobieranie faktur -------------------------------------------------------

def test_zapytanie_o_metadane_i_pobranie_faktury_czekaja_i_zostawiaja_slad(
    sesja, zegar_i_sen, conn
):
    atrapa = _Atrapa([_429("4"), httpx.Response(200, json={"invoices": [], "hasMore": False})])
    with _klient(atrapa) as http:
        strona = ksef_pull._zapytaj_metadane(
            http, _BASE, sesja, _TERAZ - timedelta(days=1), _TERAZ, 0, conn
        )
    atrapa_pobrania = _Atrapa([_429("6"), httpx.Response(200, content=b"<Faktura/>")])
    with _klient(atrapa_pobrania) as http:
        xml, _hash = ksef_pull._pobierz_fakture_xml(http, _BASE, sesja, "NIP-2026-XYZ", conn)

    assert strona == {"invoices": [], "hasMore": False}
    assert xml == b"<Faktura/>"
    assert zegar_i_sen == [4.0, 6.0]
    assert [w["sciezka"] for w in _wpisy_ponowien(conn)] == [
        "/invoices/query/metadata",
        _SCIEZKA_POBRANIA,
    ]

def test_zapytanie_o_metadane_po_wyczerpaniu_limitu_konczy_sie_bladem_pull(sesja, zegar_i_sen, conn):
    atrapa = _Atrapa([_429("60")])
    with _klient(atrapa) as http:
        with pytest.raises(
            ksef_pull.KsefError,
            match=r"/invoices/query/metadata.*HTTP 429 po 2 ponowieniach \(120 s",
        ):
            ksef_pull._zapytaj_metadane(
                http, _BASE, sesja, _TERAZ - timedelta(days=1), _TERAZ, 0, conn
            )

    assert len(atrapa.zadania) == 3

# --- wysyłka faktur ----------------------------------------------------------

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

class _Wysylka:
    """Otwarcie sesji zawsze udane; POST faktury dostaje zadaną odpowiedź.
    Każde inne żądanie poza tymi dwoma wywala test."""

    def __init__(self, odpowiedz_na_fakture: httpx.Response) -> None:
        self.odpowiedz_na_fakture = odpowiedz_na_fakture
        self.posty_faktury = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sciezka = request.url.path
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
            self.posty_faktury += 1
            return self.odpowiedz_na_fakture
        raise AssertionError(f"Nieoczekiwane zapytanie: {request.method} {sciezka}")

def test_post_faktury_z_429_nie_jest_ponawiany_i_konczy_sie_wyjatkiem_wysylki(
    sesja, zegar_i_sen, conn
):
    atrapa = _Wysylka(_429("30"))
    with _klient(atrapa) as http:
        with pytest.raises(ksef_wyslij.KsefError, match=r"Wysyłka faktury odrzucona \(429\)"):
            ksef_wyslij.wyslij_fakture(
                _BASE, sesja, b"<Faktura/>", client=http, conn=conn, przed_wyslaniem=lambda session_ref: None
            )

    assert atrapa.posty_faktury == 1
    assert zegar_i_sen == []
    assert _wpisy_ponowien(conn) == []

# --- rozstrzyganie -----------------------------------------------------------

def test_wyslij_fakture_ponawia_429_na_kazdym_bezpiecznym_kroku(sesja, zegar_i_sen, conn):
    """R104#2: 429 na otwarciu sesji, zamknięciu, statusie, liście faktur sesji i UPO jest czekane i ponawiane.
    POST faktury idzie dokładnie raz i bez 429. Czekania w kolejności kroków: 3, 4, 5, 6, 7 s (razem 25 s,
    poniżej limitu 120 s). Wpisy w dzienniku dostają kolejno ścieżki kroków z `ponawianie`."""
    do_zablokowania = {
        f"{_BASE}/sessions/online": "3",
        f"{_BASE}/sessions/online/REF/close": "4",
        f"{_BASE}/sessions/REF": "5",
        f"{_BASE}/sessions/REF/invoices": "6",
        f"{_BASE}/sessions/REF/upo/UPO-1": "7",
    }
    posty_faktury = 0
    skrot_wyslanej: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posty_faktury
        adres = str(request.url)
        if adres.endswith("/security/public-key-certificates"):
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
        if adres in do_zablokowania:
            return _429(do_zablokowania.pop(adres))
        if request.method == "POST" and adres == f"{_BASE}/sessions/online":
            return httpx.Response(200, json={"referenceNumber": "REF"})
        if request.method == "POST" and adres == f"{_BASE}/sessions/online/REF/invoices":
            posty_faktury += 1
            skrot_wyslanej["v"] = json.loads(request.content)["invoiceHash"]
            return httpx.Response(200, json={"referenceNumber": "FAK-1"})
        if request.method == "POST" and adres == f"{_BASE}/sessions/online/REF/close":
            return httpx.Response(202)
        if adres == f"{_BASE}/sessions/REF":
            return httpx.Response(
                200,
                json={
                    "status": {"code": 200, "description": "ok"},
                    "upo": {"pages": [{"referenceNumber": "UPO-1"}]},
                },
            )
        if adres == f"{_BASE}/sessions/REF/invoices":
            return httpx.Response(
                200,
                json={
                    "invoices": [
                        {
                            "ksefNumber": "1122003017-20260825-ABCDEF000000-11",
                            "invoiceHash": skrot_wyslanej["v"],
                            "status": {"code": 200},
                        }
                    ]
                },
            )
        if adres == f"{_BASE}/sessions/REF/upo/UPO-1":
            return httpx.Response(200, content=b"<UPO/>")
        raise AssertionError(f"Nieoczekiwane zapytanie: {request.method} {adres}")

    with _klient(handler) as http:
        wynik = ksef_wyslij.wyslij_fakture(
                _BASE, sesja, b"<Faktura/>", client=http, conn=conn, przed_wyslaniem=lambda session_ref: None
            )

    assert posty_faktury == 1
    assert do_zablokowania == {}
    assert wynik.przyjeta is True
    assert wynik.nr_ksef == "1122003017-20260825-ABCDEF000000-11"
    assert wynik.upo_ref == "UPO-1"
    assert wynik.upo_xml == b"<UPO/>"
    assert zegar_i_sen == [3.0, 4.0, 5.0, 6.0, 7.0]
    assert [w["sciezka"] for w in _wpisy_ponowien(conn)] == [
        "/sessions/online",
        "/sessions/online/{referenceNumber}/close",
        "/sessions/{referenceNumber}",
        "/sessions/{referenceNumber}/invoices",
        "/sessions/{referenceNumber}/upo/{upoReferenceNumber}",
    ]


def test_zapytanie_o_nasze_faktury_czeka_na_429_przed_odpowiedzia(sesja, zegar_i_sen, conn):
    atrapa = _Atrapa(
        [_429("2"), httpx.Response(200, json={"invoices": [{"ksefNumber": "K-1"}], "hasMore": False})]
    )
    with _klient(atrapa) as http:
        faktury = ksef_rozstrzygnij._zapytaj_o_nasze_faktury(
            http, _BASE, sesja, _TERAZ - timedelta(hours=48), _TERAZ + timedelta(hours=48), conn
        )

    assert [f["ksefNumber"] for f in faktury] == ["K-1"]
    assert zegar_i_sen == [2.0]
    assert [w["sciezka"] for w in _wpisy_ponowien(conn)] == ["/invoices/query/metadata"]
