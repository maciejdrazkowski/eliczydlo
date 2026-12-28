"""Testy `faktury.wystaw` — sklejenie numeracji, stopu 9a, białej listy,
budowy FA(3)+XSD i wysyłki KSeF. Wysyłka do prawdziwego `api-test` jest
w `tests/test_faktury_wystaw_e2e_ksef_test.py` (`ksef_test`, osobny,
ręczny przebieg) — tutaj `httpx.MockTransport` z ustalonymi
odpowiedziami, żeby sprawdzić SAMĄ ORKIESTRACJĘ (kolejność kroków,
aktualizacje bazy, zapis plików) bez zależności od sieci."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from eliczydlo.core import db, stop_9a
from eliczydlo.core.transakcja import transakcja
from eliczydlo.bledy import FakturyError, KonfiguracjaError, KsefError, SekretyError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import numeracja, wystaw
from eliczydlo.faktury.model import DaneFaktury, KursNbp, Podmiot, PozycjaFaktury
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksef as uslugi_ksef

from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, wstaw_rachunek_wlasny_domyslny

_SESSREF = "MOCK-SESSION-REF-1"
_AUTHREF = "MOCK-AUTH-REF-1"
_UPOREF = "MOCK-UPO-REF-1"
_KSEF_NUMBER = "MOCK-KSEF-0000000001"
_BL_REQUEST_ID = "MOCK-BL-REQUEST-1"

def _cert_mf_b64der() -> str:
    """Certyfikat samopodpisany wyłącznie po to, żeby szyfrowanie
    RSA-OAEP klucza symetrycznego sesji miało prawdziwy klucz publiczny
    do zaszyfrowania — treść certyfikatu nie jest weryfikowana przez
    kod pod testem (`ksef.wyslij` tylko wybiera i używa klucza
    publicznego), więc self-signed jest wystarczające."""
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

def _mock_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    if path.endswith("/auth/challenge"):
        return httpx.Response(200, json={"challenge": "MOCK-CHALLENGE"})
    if path.endswith("/auth/xades-signature"):
        return httpx.Response(
            200,
            json={
                "referenceNumber": _AUTHREF,
                "authenticationToken": {"token": "MOCK-AUTH-TOKEN"},
            },
        )
    if path.endswith("/auth/token/redeem"):
        return httpx.Response(
            200,
            json={
                "accessToken": {"token": "MOCK-ACCESS", "validUntil": future},
                "refreshToken": {"token": "MOCK-REFRESH", "validUntil": future},
            },
        )
    if path.endswith(f"/auth/{_AUTHREF}"):
        return httpx.Response(200, json={"status": {"code": 200}})
    if path.endswith("/security/public-key-certificates"):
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
    if path.endswith("/sessions/online"):
        return httpx.Response(200, json={"referenceNumber": _SESSREF})
    if path.endswith(f"/sessions/online/{_SESSREF}/invoices"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/online/{_SESSREF}/close"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/{_SESSREF}/invoices"):
        return httpx.Response(200, json={"invoices": [{"ksefNumber": _KSEF_NUMBER}]})
    if path.endswith(f"/sessions/{_SESSREF}"):
        return httpx.Response(
            200,
            json={
                "status": {"code": 200, "description": "ok"},
                "upo": {"pages": [{"referenceNumber": _UPOREF}]},
            },
        )
    if path.endswith(f"/sessions/{_SESSREF}/upo/{_UPOREF}"):
        return httpx.Response(
            200,
            content=b"<UPO xmlns='mock'>przyjeto</UPO>",
            headers={"Content-Type": "application/xml"},
        )
    if "/api/search/nip/" in path:
        # Biała lista VAT — ten sam `httpx.Client` (`http=`) obsługuje
        # teraz i KSeF, i `bialalista.sprawdz` (patrz `faktury/wystaw.py`),
        # więc żądanie do wykazpodatnikowvat.mf.gov.pl trafia w ten sam mock. Domyślnie
        # odpowiedź "Czynny", żeby testy niezainteresowane białą listą nie
        # dostawały niespodziewanych ostrzeżeń.
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": _BL_REQUEST_ID,
                    "requestDateTime": "2026-08-25T09:00:00",
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Czynny",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    },
                }
            },
        )
    raise AssertionError(f"Nieoczekiwane zapytanie w mocku KSeF: {request.method} {path}")

@pytest.fixture
def mock_ksef_client():
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        yield client

def _klient_offline_bez_sesji_ksef() -> httpx.Client:
    """Mock KSeF, który odpowiada WYŁĄCZNIE na białą listę VAT — krok 3
    orkiestracji NIEZALEŻNIE od trybu (patrz docstring `faktury/wystaw.py`),
    więc nawet tryb offline go potrzebuje. Każde inne żądanie — a więc
    KAŻDA próba dotknięcia sesji KSeF (`/auth/...`, `/security/...`,
    `/sessions/...`) — wywala test. To jest właśnie dowód, że tryb offline
    niczego nie wysyła, nie sam komentarz przy teście.

: `_mock_handler` w tym pliku odpowiada też na `/sessions/...`,
    bo potrzebują tego testy trybu online w TYM SAMYM module — podłączenie
    go tutaj (`mock_ksef_client`) zamockowałoby przypadkową sesję KSeF
    zamiast ją złapać. Wzorzec: `_klient_metadanych` w
    `test_ksef_rozstrzygnij.py`."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/api/search/nip/" in path:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "requestId": _BL_REQUEST_ID,
                        "requestDateTime": "2026-08-25T09:00:00",
                        "subject": {
                            "name": "Gmina Testowa",
                            "statusVat": "Czynny",
                            "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                            "accountNumbers": [],
                        },
                    }
                },
            )
        raise AssertionError(
            f"Tryb offline nie miał prawa dotknąć KSeF: {request.method} {path}"
        )

    return httpx.Client(transport=httpx.MockTransport(handler))

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma
                # domyślną wartość — spakowany katalog schem, ten sam
                # jedyny prawdziwy plik, na który wcześniej wskazywała ta
                # jawna ścieżka (uniknięcie duplikatu XSD w testach nadal
                # obowiązuje — po prostu załatwia to teraz sam domyślny
                # katalog, bez potrzeby podawania go tutaj).
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)

def _zbuduj_dane(numer: str, nabywca_nip: str = "1111111111") -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip=nabywca_nip,
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
    )

def test_wystawienie_online_pelny_lancuch_z_mockiem_ksef(conn, cfg, mock_ksef_client):
    wynik = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )

    assert wynik.numer == "FV/2026/1"
    assert wynik.status == "przyjeta"
    assert wynik.nr_ksef == _KSEF_NUMBER
    assert wynik.sciezka_xml.is_file()
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.is_file()
    assert wynik.sciezka_upo.read_bytes() == b"<UPO xmlns='mock'>przyjeto</UPO>"

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert wiersz["status"] == "przyjeta"
    assert wiersz["nr_ksef"] == _KSEF_NUMBER
    assert wiersz["ksef_session_ref"] == _SESSREF
    assert wiersz["tryb_wystawienia"] == "online"
    assert wiersz["netto"] == "1000.00"

def test_wystaw_zapisuje_znacznik_zalacznik_15_per_pozycja(conn, cfg, mock_ksef_client):
    """Migracja 0011: `zalacznik_15` musi przetrwać zapis do
    `pozycja_faktury_sprzedazy` — bez tego wznowienie przerwanego szkicu
    w kreatorze GUI traciłoby tę decyzję podatnika (patrz
    `faktury.widok.szkic_do_wznowienia`)."""

    def zbuduj_dane_z_zalacznikiem(numer: str) -> DaneFaktury:
        return DaneFaktury(
            jst=False, gv=False,
            numer=numer,
            data_wystawienia=date(2026, 8, 25),
            data_sprzedazy=date(2026, 8, 25),
            miejsce_wystawienia="Warszawa",
            sprzedawca=_SPRZEDAWCA,
            nabywca=Podmiot(
                nip="1111111111", nazwa="Gmina Testowa",
                adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo",
            ),
            tryb_vat="zwolniony_113",
            pozycje=(
                PozycjaFaktury(
                    nazwa="Laptop",
                    ilosc=Decimal("1"),
                    jm="szt",
                    cena_netto=Decimal("1000.00"),
                    stawka_vat="zw",
                    zalacznik_15=True,
                ),
                PozycjaFaktury(
                    nazwa="Materiały",
                    ilosc=Decimal("1"),
                    jm="szt",
                    cena_netto=Decimal("500.00"),
                    stawka_vat="zw",
                    zalacznik_15=False,
                ),
            ),
        )

    wynik = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=zbuduj_dane_z_zalacznikiem,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )

    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT nazwa, zalacznik_15 FROM pozycja_faktury_sprzedazy "
        "WHERE faktura_id = ? ORDER BY lp",
        (wynik.faktura_id,),
    ).fetchall()
    assert wiersze[0]["nazwa"] == "Laptop"
    assert wiersze[0]["zalacznik_15"] == 1
    assert wiersze[1]["nazwa"] == "Materiały"
    assert wiersze[1]["zalacznik_15"] == 0

def test_stop_9a_blokuje_przed_rezerwacja_numeru_zaden_numer_nie_ginie(conn, cfg):
    cfg_z_pracodawca = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={**cfg.dane_surowe, "podatki": {"nip_pracodawcow": ["1111111111"]}},
    )

    with pytest.raises(stop_9a.PodatkiError):
        wystaw.wystaw(
            cfg_z_pracodawca,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
        )

    # Kluczowy dowód: stop 9a zablokował PRZED rezerwacją numeru — baza
    # nie ma żadnego wiersza 'robocza' osieroconego przez blokadę, a
    # kolejna, dozwolona faktura i tak dostaje numer 1 (nic nie zostało
    # zmarnowane).
    assert numeracja.niedokonczony_szkic(conn, rok=2026) is None
    conn.row_factory = sqlite3.Row
    assert conn.execute("SELECT COUNT(*) AS n FROM faktura_sprzedazy").fetchone()["n"] == 0

    wynik = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
    )
    assert wynik.numer == "FV/2026/1"

def test_tryb_offline_nie_dotyka_sieci_i_ustawia_status_offline(conn, cfg):
    # Tryb offline nigdy nie dotyka KSeF — ale `bialalista.sprawdz` jest
    # krokiem 3 orkiestracji NIEZALEŻNIE od trybu (patrz docstring modułu
    # `faktury/wystaw.py`), więc `http` wciąż jest potrzebny: bez niego
    # biała lista łączyłaby się naprawdę, blokowana dopiero przez
    # `tests/conftest.py::_zablokuj_siec_httpx`.
    #
    #: dowodem jest KLIENT, nie ten komentarz. `mock_ksef_client`
    # (współdzielony `_mock_handler`) odpowiada też na `/sessions/...`, bo
    # potrzebują tego testy trybu online w tym samym module — przypadkowe
    # dotknięcie sesji KSeF z trybu offline dostałoby więc od niego
    # POPRAWNĄ odpowiedź i test przeszedłby mimo regresji.
    # `_klient_offline_bez_sesji_ksef` odpowiada WYŁĄCZNIE na białą listę,
    # każde inne żądanie wywala test.
    with _klient_offline_bez_sesji_ksef() as klient:
        wynik = wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient,
        )
    assert wynik.status == "offline"
    assert wynik.nr_ksef is None
    assert wynik.sciezka_upo is None
    assert wynik.sciezka_xml.is_file()

def test_pierwsza_sprzedaz_wystawiona_true_odmawia_przed_numerem(conn, cfg):
    # Faktury wystawione przed programem: numer 1 powtórzyłby numer z poprzedniego programu, więc odmowa,
    # a rezerwacji numeru nie ma (zero wierszy w faktura_sprzedazy).
    cfg_z_poprzednimi = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "pierwsza_sprzedaz_wystawiona": True},
        },
    )
    with pytest.raises(wystaw.FakturyError, match="pierwsza_sprzedaz_wystawiona") as blad:
        wystaw.wystaw(
            cfg_z_poprzednimi,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
        )
    assert blad.value.kod == "faktury.numeracja_przed_programem"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def _cfg_z_pierwsza(cfg: Konfiguracja, wartosc: object) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "pierwsza_sprzedaz_wystawiona": wartosc},
        },
    )


def test_pierwsza_sprzedaz_true_nie_blokuje_gdy_seria_roku_ma_faktury_programu(conn, cfg):
    # Pierwsza faktura wystawiona przez program daje bazie ostatni numer, więc klucz true nie wstrzymuje
    # kolejnej: FV/2026/1, potem FV/2026/2 (ręcznie: numeracja ciągła od 1).
    http = _klient_offline_bez_sesji_ksef()
    pierwsza = wystaw.wystaw(cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline", http=http)
    druga = wystaw.wystaw(
        _cfg_z_pierwsza(cfg, True), conn, zbuduj_dane=_zbuduj_dane, rok=2026,
        nabywca_nip="1111111111", tryb="offline", http=http,
    )
    assert (pierwsza.numer, druga.numer) == ("FV/2026/1", "FV/2026/2")


def test_pierwsza_sprzedaz_true_odmawia_w_roku_bez_faktur_programu(conn, cfg):
    # Po zmianie roku klucz true zostaje w configu, a nowy rok nie ma jeszcze żadnej faktury programu: numeracja
    # zaczęłaby się od 1, więc odmowa przed rezerwacją numeru. W bazie zostaje jedna faktura z roku 2026.
    http = _klient_offline_bez_sesji_ksef()
    wystaw.wystaw(cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline", http=http)
    with pytest.raises(wystaw.FakturyError, match="pierwsza_sprzedaz_wystawiona") as blad:
        wystaw.wystaw(
            _cfg_z_pierwsza(cfg, True), conn, zbuduj_dane=_zbuduj_dane, rok=2027,
            nabywca_nip="1111111111", tryb="offline", http=http,
        )
    assert blad.value.kod == "faktury.numeracja_przed_programem"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1


def test_pierwsza_sprzedaz_inny_typ_niz_bool_odmawia_konfiguracji(conn, cfg):
    # Napis "true" nie jest wartością logiczną TOML: program nie zgaduje, czy numeracja jest przed programem.
    with pytest.raises(KonfiguracjaError, match="true albo false") as blad:
        wystaw.wystaw(
            _cfg_z_pierwsza(cfg, "true"), conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=_klient_offline_bez_sesji_ksef(),
        )
    assert blad.value.kod == "konfiguracja.pierwsza_sprzedaz_wystawiona"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_firma_bez_metody_kasowej_i_bez_daty_rozpoczecia_wystawia_fakture(conn, cfg):
    # Profil bez metody kasowej (art. 21 ust. 1 ustawy o VAT) nie czyta daty rozpoczęcia, więc pusta data w configu
    # (wzór serwera) nie blokuje faktury. Gdyby wystawienie ją czytało, odmowa padłaby przed numerem.
    oznacz_profil_vat(conn)
    cfg_bez_daty = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": "", "pierwsza_sprzedaz_wystawiona": False},
        },
    )
    wynik = wystaw.wystaw(
        cfg_bez_daty, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
        nabywca_nip="1111111111", tryb="offline", http=_klient_offline_bez_sesji_ksef(),
    )
    assert wynik.numer == "FV/2026/1"
    assert wynik.metoda_kasowa is False
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1


def test_niezgodny_nip_nabywcy_z_dane_faktury_jest_bledem_budowniczego(conn, cfg):
    with pytest.raises(wystaw.FakturyError, match="NIP nabywcy"):
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=lambda numer: _zbuduj_dane(numer, nabywca_nip="9999999999"),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
        )

def test_przerwana_wysylka_blokuje_ponowna_zamiast_wyslac_duplikat(
    conn, cfg, monkeypatch, mock_ksef_client
):
    """Kontrakt zadanie: wysyłki do KSeF nie da się wycofać.

    Proces zabity w trakcie żądania HTTP zostawia stan, w którym program
    NIE WIE, czy faktura w KSeF jest. Wznowienie musi wtedy odmówić —
    ponowna wysyłka na ślepo dałaby duplikat w rejestrze krajowym.
    """

    def padnij_w_trakcie_wysylki(*a, **k):
        raise httpx.ReadTimeout("połączenie zerwane w trakcie żądania")

    #: goły string tu przechodził tylko dlatego, że wysyłka pada
    # wcześniej (`padnij_w_trakcie_wysylki` niżej) — `wystaw` nigdy nie
    # dochodzi do linii, która czyta `sesja.ostrzezenia_bezpieczenstwa`
    # `uwierzytelnij` deklaruje `-> SesjaKSeF`; `monkeypatch`
    # jest niewidoczny dla mypy, więc stub kłamiący o typie wybuchłby
    # dopiero na realnym biegu, przy następnej zmianie kolejności w
    # `wystaw` albo kolejnym polu na `SesjaKSeF` — zwracamy prawdziwą
    # instancję zamiast zostawiać to na potem.
    przyszlosc = datetime.now(timezone.utc) + timedelta(hours=1)
    sesja_prawdziwa = SesjaKSeF(
        access_token=TokenSesyjny(token="TEST-ACCESS", wazny_do=przyszlosc),
        refresh_token=TokenSesyjny(token="TEST-REFRESH", wazny_do=przyszlosc),
    )
    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", lambda *a, **k: sesja_prawdziwa)
    monkeypatch.setattr(wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(padnij_w_trakcie_wysylki))

    with pytest.raises(httpx.ReadTimeout):
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            # `ksef_auth.uwierzytelnij`/`ksef_wyslij.wyslij_fakture` są
            # podmienione wyżej, ale `bialalista.sprawdz` biegnie PRZED
            # nimi i nadal woła prawdziwy HTTP bez tego mocka.
            http=mock_ksef_client,
        )

    # Znacznik zamiaru wysyłki przeżył awarię — to on odróżnia
    # "nie wysłano" od "wysłano i nie wiadomo, co się stało".
    conn.row_factory = sqlite3.Row
    proby = conn.execute("SELECT * FROM proba_wysylki_ksef").fetchall()
    assert len(proby) == 1
    assert proby[0]["zakonczono_ts"] is None
    assert "ReadTimeout" in proby[0]["szczegoly"]

    # Druga próba nie może ruszyć do sieci.
    monkeypatch.setattr(
        wystaw.ksef_wyslij,
        "wyslij_fakture",
        atrapa_wysylki(lambda *a, **k: pytest.fail("wysyłka nie miała prawa się powtórzyć")),
    )
    with pytest.raises(KsefError) as e:
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
        )
    assert "FV/2026/1" in str(e.value)
    assert "duplikat" in str(e.value)

def test_udana_wysylka_zamyka_probe(conn, cfg, mock_ksef_client):
    """Zamknięta próba nie blokuje niczego — kolejna faktura idzie
    normalnie."""
    wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )
    conn.row_factory = sqlite3.Row
    proba = conn.execute("SELECT * FROM proba_wysylki_ksef").fetchone()
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "przyjeta"
    assert proba["nr_ksef"] == _KSEF_NUMBER

    drugi = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=lambda numer: _zbuduj_dane(numer),
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )
    assert drugi.numer == "FV/2026/2"

def test_wycofanie_zapisu_szkicu_nie_zostawia_xml_na_dysku(
    conn, cfg, monkeypatch, mock_ksef_client
):
    """zasada programu: rollback bazy nie może zostawiać sierot na dysku.

    Regresja: `po_zatwierdzeniu` wołane POZA blokiem transakcji wykonuje
    akcję natychmiast (tak jest udokumentowane), więc rejestracja zapisu
    pliku o jedną linię za wcześnie po cichu wraca do starego zachowania —
    plik na dysku, wiersza w bazie nie ma.
    """
    prawdziwy_zapisz = wystaw.dziennik.zapisz

    def padnij_na_wpisie_zbudowania(polaczenie, *, operacja, **k):
        if operacja == "faktura_zbudowana":
            raise sqlite3.OperationalError("symulowana awaria tuz przed commitem")
        return prawdziwy_zapisz(polaczenie, operacja=operacja, **k)

    monkeypatch.setattr(wystaw.dziennik, "zapisz", padnij_na_wpisie_zbudowania)

    with pytest.raises(sqlite3.OperationalError):
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=mock_ksef_client,
        )

    monkeypatch.undo()
    katalog = cfg.sciezka("biezace") / "2026" / "sprzedaz"
    assert list(katalog.glob("*.xml")) == [], "XML nie ma prawa przeżyć wycofania"

    # Wiersz szkicu został (numer jest przydzielony na zawsze — 
    # zadanie), ale bez danych faktury: sciezka_xml musi być pusta.
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM faktura_sprzedazy").fetchone()
    assert wiersz["status"] == "robocza"
    assert wiersz["sciezka_xml"] is None

def test_wystawiona_faktura_trafia_do_rejestru_dokumentow(conn, cfg, mock_ksef_client):
    """. Ekran „Dokumenty" ma pokazywać wszystko, co przeszło przez
    firmę — także to, co firma sama wystawiła. Rejestr obejmujący
    wyłącznie dokumenty przychodzące byłby rejestrem połowy prawdy."""
    from eliczydlo.dokumenty import model as dokumenty_model

    wynik = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )

    conn.row_factory = sqlite3.Row
    dokument = conn.execute(
        "SELECT * FROM dokument WHERE encja_typ = 'faktura_sprzedazy'"
    ).fetchone()
    assert dokument is not None
    assert dokument["numer_dokumentu"] == wynik.numer
    assert dokument["zrodlo"] == "wystawienie"
    assert dokument["sciezka"] == str(wynik.sciezka_xml)
    assert dokument["hash_sha256"] == dokumenty_model.skrot(
        wynik.sciezka_xml.read_bytes()
    ), "skrót ma opisywać plik, który naprawdę leży na dysku"
    assert dokument["nr_ksef"] == _KSEF_NUMBER, (
        "numer KSeF dochodzi dopiero po przyjęciu faktury i musi trafić "
        "do rejestru — inaczej dokument zostaje bez identyfikatora, po "
        "którym jedynie da się go zestawić z tym, co ma Ministerstwo"
    )

def test_wznowiony_szkic_nie_mnozy_wpisow_w_rejestrze(conn, cfg, mock_ksef_client, monkeypatch):
    """Logowanie do KSeF pada po zapisie XML i wiersza w `dokument`, więc szkic zostaje z już przydzielonym
    numerem i wpisem w rejestrze. Ponowne wystawienie tego samego szkicu buduje XML od nowa. Rejestr ma po tym
    pokazywać JEDEN dokument, bo jedna faktura to jeden dokument, a jego skrót ma opisywać plik z dysku.

    Bez `zapomnij_o_encji` w `faktury/wystaw.py` ponowienie zostawiłoby dwa wiersze dla jednej faktury.
    Ręcznie: jedna faktura, jeden szkic, jeden wpis rejestru po obu próbach."""
    from eliczydlo.dokumenty import model as dokumenty_model
    from eliczydlo.faktury.numeracja import zarezerwuj_numer

    zarezerwuj_numer(conn, rok=2026)

    def nie_dziala(*a, **k):
        raise httpx.ConnectError("KSeF nie odpowiada")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", nie_dziala)
    with pytest.raises(KsefError) as blad:
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=mock_ksef_client,
        )
    assert blad.value.kod == "ksef.logowanie_bez_lacza"
    assert conn.execute(
        "SELECT count(*) FROM dokument WHERE encja_typ = 'faktura_sprzedazy'"
    ).fetchone()[0] == 1, "po nieudanym logowaniu wiersz z pierwszym XML-em już istnieje"

    monkeypatch.undo()
    wynik = wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=mock_ksef_client,
    )

    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT numer_dokumentu, hash_sha256, nr_ksef FROM dokument WHERE encja_typ = 'faktura_sprzedazy'"
    ).fetchall()
    assert len(wiersze) == 1
    assert wiersze[0]["numer_dokumentu"] == wynik.numer == "FV/2026/1"
    assert wiersze[0]["hash_sha256"] == dokumenty_model.skrot(wynik.sciezka_xml.read_bytes())
    assert wiersze[0]["nr_ksef"] == _KSEF_NUMBER

def test_szkic_bez_proby_nie_przyjmuje_innego_nabywcy(conn, cfg, mock_ksef_client, monkeypatch):
    """Logowanie pada dla nabywcy A, więc szkic A zostaje bez próby wysyłki. Wystawienie dla nabywcy B tej serii ma
    odmówić `faktury.szkic_innego_nabywcy` przed rezerwacją numeru: wiersz A i jego dane zostają takie same.
    Ten sam nabywca A z inną kwotą przechodzi i dostaje ten sam numer, bo to poprawka tej samej sprzedaży."""
    def nie_dziala(*a, **k):
        raise httpx.ConnectError("KSeF nie odpowiada")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", nie_dziala)
    with pytest.raises(KsefError):
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="online",
            srodowisko="test", http=mock_ksef_client,
        )
    przed = conn.execute("SELECT id, numer, nabywca_nip, nabywca_nazwa, netto FROM faktura_sprzedazy").fetchall()
    assert len(przed) == 1

    with pytest.raises(FakturyError) as blad:
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=lambda numer: _zbuduj_dane(numer, nabywca_nip="2222222222"),
            rok=2026, nabywca_nip="2222222222", tryb="online", srodowisko="test", http=mock_ksef_client,
        )
    assert blad.value.kod == "faktury.szkic_innego_nabywcy"
    assert "Nic nie zapisano" in str(blad.value)
    assert "zamknij-szkic" in str(blad.value)
    assert conn.execute("SELECT id, numer, nabywca_nip, nabywca_nazwa, netto FROM faktura_sprzedazy").fetchall() == przed
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0

    monkeypatch.undo()
    def inna_kwota(numer: str) -> DaneFaktury:
        dane = _zbuduj_dane(numer)
        return replace(dane, pozycje=(replace(dane.pozycje[0], cena_netto=Decimal("2000.00")),))

    wynik = wystaw.wystaw(
        cfg, conn, zbuduj_dane=inna_kwota, rok=2026, nabywca_nip="1111111111", tryb="online",
        srodowisko="test", http=mock_ksef_client,
    )
    assert wynik.numer == "FV/2026/1"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1


def _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch) -> int:
    """Logowanie pada przed próbą wysyłki, więc szkic dla nabywcy A zostaje `robocza` bez próby. Zwraca jego id."""
    def nie_dziala(*a, **k):
        raise httpx.ConnectError("KSeF nie odpowiada")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", nie_dziala)
    with pytest.raises(KsefError):
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="online",
            srodowisko="test", http=mock_ksef_client,
        )
    monkeypatch.undo()
    return int(conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0])


def test_zamkniecie_szkicu_bez_proby_nie_pyta_ksef_i_zwalnia_numer_dla_nowego_nabywcy(
    conn, cfg, mock_ksef_client, monkeypatch
):
    """Szkic A bez próby zamyka się bez logowania i bez pytania KSeF. Potem wystawienie dla B bierze kolejny numer,
    a szkic A zostaje `odrzucona` bez numeru KSeF."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)

    def bez_ksef(*a, **k):
        raise AssertionError("zamknięcie szkicu bez próby nie pyta KSeF")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", bez_ksef)
    ksef_rozstrzygnij.zamknij_szkic_nie_do_ponowienia(
        cfg, conn, szkic_id, uzasadnienie="nabywca się pomylił", potwierdzono=True, http=mock_ksef_client,
    )
    assert tuple(conn.execute("SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (szkic_id,)).fetchone()) == (
        "odrzucona", None,
    )

    monkeypatch.undo()
    wynik = wystaw.wystaw(
        cfg, conn, zbuduj_dane=lambda numer: _zbuduj_dane(numer, nabywca_nip="2222222222"), rok=2026,
        nabywca_nip="2222222222", tryb="offline", srodowisko="test", http=mock_ksef_client,
    )
    assert wynik.numer == "FV/2026/2"


def test_szkic_robocza_offline_bez_proby_zamyka_sie_bez_zapytania_http(conn, cfg, mock_ksef_client, monkeypatch):
    """Szkic `robocza` z trybem offline i bez próby zamyka się bez logowania i bez żadnego zapytania HTTP."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET tryb_wystawienia = 'offline' WHERE id = ?", (szkic_id,))
    conn.commit()

    def zakaz_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"zamknięcie szkicu bez próby wysłało zapytanie: {request.url}")

    def bez_ksef(*a, **k):
        raise AssertionError("zamknięcie szkicu bez próby nie loguje się do KSeF")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", bez_ksef)
    klient = httpx.Client(transport=httpx.MockTransport(zakaz_http))
    ksef_rozstrzygnij.zamknij_szkic_nie_do_ponowienia(
        cfg, conn, szkic_id, uzasadnienie="szkic offline", potwierdzono=True, http=klient,
    )
    assert tuple(conn.execute("SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (szkic_id,)).fetchone()) == (
        "odrzucona", None,
    )


def _wstaw_odrzucona_zastepowana(conn) -> int:
    """Faktura FV/2026/90 odrzucona przez KSeF i bez numeru KSeF: cel zastąpienia albo korygowana dla szkicu w testach."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, status, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, nr_ksef, seria, tryb_wystawienia
        ) VALUES (
            'FV/2026/90', 2026, 90, 'odrzucona', '2026-08-20', '2026-08-20',
            '1122003017', '1111111111', 'Nabywca', 'ul. Testowa 2, Kraków',
            'vat', '1000.00', '230.00', '1230.00', NULL, 'FV', 'online'
        )
        """
    )
    conn.commit()
    return int(cur.lastrowid)


def _zamknij_szkic_bez_proby_przez_usluge(cfg, conn, szkic_id, mock_ksef_client, monkeypatch):
    """Zamknięcie jak `faktury zamknij-szkic`: usługa z kontekstem, bez logowania i bez zapytania KSeF. Usługa odmawia
    pracy na bazie bez właściciela, więc test go zapisuje (jak każdy test mutujący przez usługę)."""
    oznacz_podmiot(conn)

    def bez_ksef(*a, **k):
        raise AssertionError("zamknięcie szkicu bez próby nie loguje się do KSeF")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", bez_ksef)
    return uslugi_ksef.zamknij_szkic_nie_do_ponowienia(
        cfg, conn, szkic_id, kontekst=kontekst_testowy(), uzasadnienie="nabywca się pomylił", potwierdzono=True,
        http=mock_ksef_client,
    )


def test_zamkniecie_szkicu_bez_proby_nie_wchodzi_na_liste_odrzuconych(conn, cfg, mock_ksef_client, monkeypatch):
    """Szkic, który nie wyszedł do KSeF, nie ma czego dosyłać ani zastępować: po zamknięciu nie jest na liście
    `faktury odrzucone`. Odrzucona faktura z KSeF na tej liście zostaje, więc lista działa."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)
    odrzucona_id = _wstaw_odrzucona_zastepowana(conn)

    _zamknij_szkic_bez_proby_przez_usluge(cfg, conn, szkic_id, mock_ksef_client, monkeypatch)

    assert [f.faktura_id for f in uslugi_faktury.odrzucone(conn)] == [odrzucona_id]


def test_zamkniecie_szkicu_bez_proby_bez_zastepowania_radzi_nowa_fakture(conn, cfg, mock_ksef_client, monkeypatch):
    """Szkic bez próby, który nikogo nie zastępował: zamiast `--zastepuje` program każe wystawić nową fakturę."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)

    wynik = _zamknij_szkic_bez_proby_przez_usluge(cfg, conn, szkic_id, mock_ksef_client, monkeypatch)

    assert wynik.rozstrzygniecie.proba_id is None
    assert "wystaw nową fakturę" in wynik.zamiast
    assert "nic nie zastępuje" in wynik.zamiast
    assert "--zastepuje" not in wynik.zamiast


def test_zamkniecie_szkicu_bez_proby_zastepujacego_radzi_zastepowana_fakture(conn, cfg, mock_ksef_client, monkeypatch):
    """Szkic bez próby, który zastępował FV/2026/90: zastępcza idzie za FV/2026/90, a nie za numerem szkicu."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)
    zastepowana_id = _wstaw_odrzucona_zastepowana(conn)
    conn.execute("UPDATE faktura_sprzedazy SET zastepuje_fakture_id = ? WHERE id = ?", (zastepowana_id, szkic_id))
    conn.commit()

    wynik = _zamknij_szkic_bez_proby_przez_usluge(cfg, conn, szkic_id, mock_ksef_client, monkeypatch)

    assert "--zastepuje FV/2026/90" in wynik.zamiast
    assert "FV/2026/1" not in wynik.zamiast


def test_szkic_bez_proby_z_inna_korekta_nazywa_korygowana_fakture(conn, cfg, mock_ksef_client, monkeypatch):
    """Szkic bez próby zapisany jako korekta FV/2026/90, a wystawienie koryguje inną fakturę: odmowa podaje numer
    korygowanej faktury ze szkicu, żeby wiadomo było, którą korektę dokończyć. Nic nie zapisano."""
    szkic_id = _szkic_bez_proby_nabywcy_a(cfg, conn, mock_ksef_client, monkeypatch)
    korygowana_id = _wstaw_odrzucona_zastepowana(conn)
    # Korekta (seria FK) wymaga pary koryguje_fakture_id i typ_korekty (CHECK w schemacie).
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (korygowana_id, szkic_id),
    )
    conn.commit()
    szkic = numeracja.niedokonczony_szkic(conn, rok=2026, seria="FK")

    with pytest.raises(FakturyError) as blad:
        wystaw._sprawdz_szkic_innego_nabywcy(
            conn, szkic, nabywca=_zbuduj_dane("FV/2026/1").nabywca, koryguje_fakture_id=None,
        )

    assert blad.value.kod == "faktury.szkic_innego_nabywcy"
    assert "FV/2026/90" in str(blad.value)
    assert "faktury koryguj --faktura FV/2026/90" in str(blad.value)
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (szkic_id,)).fetchone()[0] == "robocza"


def test_domyslny_rachunek_w_innej_walucie_odmawia_przed_numerem(conn, cfg, mock_ksef_client):
    """Faktura w PLN z domyślnym rachunkiem EUR wychodzi z obcym IBAN-em. Odmowa idzie przed rezerwacją numeru:
    żadnego wiersza faktury i żadnej numeracji. Konto PLN przy fakturze walutowej i konto bez waluty przy PLN przechodzą."""
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR' WHERE domyslny = 1")
    conn.commit()
    with pytest.raises(FakturyError) as blad:
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline",
            srodowisko="test", http=mock_ksef_client,
        )
    assert blad.value.kod == "faktury.rachunek_w_innej_walucie"
    assert "PLN" in str(blad.value) and "EUR" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    assert numeracja.niedokonczony_szkic(conn, rok=2026) is None

    conn.execute("UPDATE rachunek_bankowy SET waluta = NULL WHERE domyslny = 1")
    conn.commit()
    wynik = wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline",
        srodowisko="test", http=mock_ksef_client,
    )
    assert wynik.numer == "FV/2026/1"


_NIP_NABYWCY_SPOZA_UE = "987654321"


def _zbuduj_eur(numer: str) -> DaneFaktury:
    """Faktura w EUR: stawki walutowe (0 EX) wymagają nabywcy spoza kraju z NrID, a kursy NBP są dwa (VAT i KPiR)."""
    dane = _zbuduj_dane(numer)
    kurs = KursNbp(waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24))
    kurs_pit = KursNbp(waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 24))
    nabywca = Podmiot(
        nip=_NIP_NABYWCY_SPOZA_UE, nazwa="Sample Inc", adres_l1="5th Avenue 1", adres_l2="New York",
        kod_kraju="US", rodzaj_id="nr_id",
    )
    return replace(
        dane, waluta="EUR", kurs=kurs, kurs_pit=kurs_pit, tryb_vat="vat", nabywca=nabywca,
        pozycje=(replace(dane.pozycje[0], stawka_vat="0 EX"),),
    )


def test_faktura_w_walucie_przy_koncie_pln_nie_jest_odmawiana_przez_ten_warunek(conn, cfg, mock_ksef_client):
    """Konto PLN nie blokuje faktury walutowej: faktura EUR z kontem PLN powstaje."""
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN' WHERE domyslny = 1")
    conn.commit()
    wynik = wystaw.wystaw(
        cfg, conn,
        zbuduj_dane=_zbuduj_eur,
        rok=2026, nabywca_nip=_NIP_NABYWCY_SPOZA_UE, tryb="offline", srodowisko="test", http=mock_ksef_client,
    )
    assert wynik.numer == "FV/2026/1"


def _mock_handler_bl_status_zwolniony(request: httpx.Request) -> httpx.Response:
    """Jak `_mock_handler`, ale biała lista odpowiada realnym statusem
    VAT innym niż 'Czynny'. Dotąd żaden test tego pliku nie sprawdzał tej
    gałęzi: `http=mock_ksef_client` daje biały liście milczące 'Czynny',
    a testy bez `http` łapały zablokowaną sieć jako `blad` — obie ścieżki
    to ODPOWIEDŹ AWARYJNA, nie odpowiedź wykazu MF."""
    path = request.url.path
    if "/api/search/nip/" in path:
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": "MOCK-BL-REQUEST-ZWOLNIONY",
                    "requestDateTime": "2026-08-25T09:00:00",
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Zwolniony",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    },
                }
            },
        )
    return _mock_handler(request)

def test_biala_lista_odpowiedz_ze_statusem_innym_niz_czynny_trafia_do_wyniku_i_bazy(
    conn, cfg
):
    """Sedno: `faktury.wystaw` wołał
    `bialalista.sprawdz` BEZ `client=`, więc na biegu testów z
    zablokowaną siecią biała lista zawsze kończyła się `blad` — ścieżką
    AWARII, nigdy ścieżką ODPOWIEDZI. Ten test podstawia `MockTransport`
    zwracający realistyczną odpowiedź wykazu MF ze statusem innym niż
    'Czynny' i sprawdza, że ostrzeżenie i zapisany JSON pochodzą z TEJ
    odpowiedzi, a nie z komunikatu o awarii sieci."""
    with httpx.Client(
        transport=httpx.MockTransport(_mock_handler_bl_status_zwolniony)
    ) as client:
        wynik = wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=client,
        )

    assert wynik.ostrzezenia_bialej_listy == [
        "Kontrahent NIP 1111111111 ma status VAT 'Zwolniony' "
        "(nie 'Czynny') na dzień sprawdzenia."
    ]

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT weryfikacja_bialej_listy FROM faktura_sprzedazy WHERE numer = ?",
        (wynik.numer,),
    ).fetchone()
    zapisane = json.loads(wiersz["weryfikacja_bialej_listy"])
    assert zapisane == {"znaleziony": True, "status_vat": "Zwolniony", "blad": None}

def _zbuduj_dane_z_data(data_wystawienia: date):
    def zbuduj(numer: str) -> DaneFaktury:
        return replace(_zbuduj_dane(numer), data_wystawienia=data_wystawienia)

    return zbuduj

def test_offline24_przechodzi_bez_deklaracji_i_zostawia_pusty_przypadek(conn, cfg):
    """Tryb offline bez --awaria to offline24 (art. 106nda ust. 1-2
    ustawy o VAT): legalny także od 1.01.2027 — odmowa sprzed tej
    poprawki odmawiała czynności legalnej, bo 31.12.2026 kończył się
    tylko wyjątek z art. 145m (poza KSeF bez dosyłki, sprzedaż do
    10 000 zł w miesiącu). Kolumna offline_przypadek zostaje NULL: termin
    dosyłki (następny dzień roboczy po wystawieniu, ust. 2) liczy się
    z samej daty wystawienia, nie z deklaracji."""
    with _klient_offline_bez_sesji_ksef() as klient:
        wynik = wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane_z_data(date(2027, 1, 4)),
            rok=2027,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient,
        )
    assert wynik.status == "offline"

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT offline_przypadek FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert wiersz["offline_przypadek"] is None

def test_deklarowany_przypadek_awarii_wchodzi_do_bazy_i_dziennika(conn, cfg):
    """Deklaracja przypadku ('niedostepnosc' = niedostępność KSeF,
    art. 106nh ustawy o VAT) zostaje w kolumnie offline_przypadek
    (migracja 0052) i w dzienniku zdarzeń: po latach widać, dlaczego
    faktura nie poszła przez KSeF i który termin dosyłki ją wiązał —
    przepisy rozróżniają awarię ogłoszoną w Biuletynie Informacji
    Publicznej (art. 106nf), niedostępność (art. 106nh) i komunikat
    w środkach przekazu bez dosyłki (art. 106ng), więc dowód musi
    przechować KONKRETNY przypadek, nie wartość boolowską."""
    with _klient_offline_bez_sesji_ksef() as klient:
        wynik = wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane_z_data(date(2027, 1, 4)),
            rok=2027,
            nabywca_nip="1111111111",
            tryb="offline",
            offline_przypadek="niedostepnosc",
            http=klient,
        )
    assert wynik.status == "offline"

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT offline_przypadek FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert wiersz["offline_przypadek"] == "niedostepnosc"

    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_offline' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert wpis is not None
    assert json.loads(wpis["dane_po"])["offline_przypadek"] == "niedostepnosc"

def test_rok_serii_inny_niz_data_wystawienia_odmawia_przed_numerem(conn, cfg):
    """Faktura z datą 4.01.2027 wystawiona z listy roku 2026 dostałaby numer FV/2026/N i poszłaby do KSeF
    z datą 2027. Odmowa idzie przed rezerwacją numeru: w bazie nie ma ani szkicu, ani faktury."""
    with pytest.raises(wystaw.FakturyError, match="innym roku") as blad:
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane_z_data(date(2027, 1, 4)),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            srodowisko="test",
        )
    assert blad.value.kod == "faktury.wystaw_faktury"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_przypadek_awarii_przy_trybie_online_odmawia_i_nie_rezerwuje_numeru(conn, cfg):
    """--awaria przy trybie online jest sprzecznością: faktura online
    idzie do KSeF od razu i nie ma czego deklarować. Odmowa zamiast
    cichego zignorowania (reguła twarda 5), PRZED rezerwacją numeru
    (reguła twarda 8): baza zostaje bez wiersza i bez zużytego numeru."""
    with pytest.raises(wystaw.FakturyError, match="--awaria"):
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            offline_przypadek="niedostepnosc",
            http=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
        )
    assert numeracja.niedokonczony_szkic(conn, rok=2026) is None
    conn.row_factory = sqlite3.Row
    assert conn.execute("SELECT COUNT(*) AS n FROM faktura_sprzedazy").fetchone()["n"] == 0

def _plaski_certyfikat_ksef(cfg) -> None:
    """Certyfikat testowy w starym, płaskim układzie: wprost w katalogu wspólnym, bez katalogu NIP-u."""
    cfg.sekrety_katalog_wspolny.mkdir(parents=True, exist_ok=True)
    (cfg.sekrety_katalog_wspolny / "ksef-test.p12").write_bytes(b"stary-plik")


def test_plaski_certyfikat_odmawia_przed_numerem_i_wysylka_nie_zaczyna_sie(conn, cfg):
    """Wystawienie online z certyfikatem w płaskim układzie odmawia PRZED rezerwacją numeru
    (reguła twarda 8). Wcześniej rezerwowało numer, pisało XML i otwierało próbę KSeF, która
    zostawała otwarta, choć do sieci nic nie poszło. Baza zostaje bez szkicu, próby i wiersza."""
    _plaski_certyfikat_ksef(cfg)
    with pytest.raises(SekretyError, match="starym, wspólnym katalogu") as blad:
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
        )
    assert blad.value.kod == "sekrety.uklad_plaski"
    assert numeracja.niedokonczony_szkic(conn, rok=2026) is None
    conn.row_factory = sqlite3.Row
    assert conn.execute("SELECT COUNT(*) AS n FROM faktura_sprzedazy").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM proba_wysylki_ksef").fetchone()["n"] == 0


def test_plaski_certyfikat_nie_odmawia_wystawienia_offline(conn, cfg):
    """Offline nie łączy się z KSeF, więc płaski plik certyfikatu go nie dotyczy."""
    _plaski_certyfikat_ksef(cfg)
    with _klient_offline_bez_sesji_ksef() as klient:
        wynik = wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient,
        )
    assert wynik.status == "offline"


def test_nieznany_przypadek_offline_odmawia_i_nie_rezerwuje_numeru(conn, cfg):
    """Wartości spoza 'awaria'/'niedostepnosc'/'komunikat' są odmawiane,
    nie interpretowane: każdy znany przypadek ma INNĄ dosyłkę (art. 106nf
    ust. 4, art. 106nh ust. 2, art. 106ng bez dosyłki), więc zapisanie
    nieznanego słowa do bazy byłoby zgadywaniem skutków (reguła
    twarda 5)."""
    with pytest.raises(wystaw.FakturyError, match="nie zgaduje"):
        wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane_z_data(date(2027, 1, 4)),
            rok=2027,
            nabywca_nip="1111111111",
            tryb="offline",
            offline_przypadek="katastrofa",
            http=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
        )
    assert numeracja.niedokonczony_szkic(conn, rok=2027) is None
    conn.row_factory = sqlite3.Row
    assert conn.execute("SELECT COUNT(*) AS n FROM faktura_sprzedazy").fetchone()["n"] == 0


def test_nieudane_logowanie_do_ksef_nie_zamyka_drogi_offline(conn, cfg, mock_ksef_client, monkeypatch):
    """Przed wysłaniem czegokolwiek nie ma czego rozstrzygać: szkic zostaje i daje się od razu wystawić offline."""

    def nie_dziala(*a, **k):
        raise httpx.ConnectError("KSeF nie odpowiada")

    monkeypatch.setattr(wystaw.ksef_auth, "uwierzytelnij", nie_dziala)
    wspolne = dict(
        zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", srodowisko="test", http=mock_ksef_client
    )
    # Błąd połączenia z logowaniem wychodzi jako KsefError z własnym kodem, a httpx.ConnectError zostaje przyczyną.
    with pytest.raises(KsefError) as blad:
        wystaw.wystaw(cfg, conn, tryb="online", **wspolne)
    assert blad.value.kod == "ksef.logowanie_bez_lacza"
    assert isinstance(blad.value.__cause__, httpx.ConnectError)
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0

    wynik = wystaw.wystaw(cfg, conn, tryb="offline", offline_przypadek="niedostepnosc", **wspolne)
    assert (wynik.numer, wynik.status) == ("FV/2026/1", "offline")


def _ksef_odrzuca_otwarcie_sesji(request: httpx.Request) -> httpx.Response:
    if request.method == "POST" and request.url.path.endswith("/sessions/online"):
        return httpx.Response(503, json={"status": {"code": 503, "description": "niedostepny"}})
    return _mock_handler(request)


def _ksef_sesja_sesja1_zrywa_wysylke(request: httpx.Request) -> httpx.Response:
    if request.method == "POST" and request.url.path.endswith("/sessions/online"):
        return httpx.Response(200, json={"referenceNumber": "SESJA-1"})
    if request.method == "POST" and request.url.path.endswith("/sessions/online/SESJA-1/invoices"):
        raise httpx.ReadTimeout("brak odpowiedzi KSeF", request=request)
    return _mock_handler(request)


def test_odrzucone_otwarcie_sesji_nie_zostawia_proby_a_offline_wysyla_ta_sama_tresc(conn, cfg, mock_ksef_client):
    """KSeF nie otworzył sesji (503 na POST /sessions/online): faktura nie wyszła, więc nie ma czego rozstrzygać.
    Próba nie powstaje, a ta sama treść wystawiona offline przechodzi z tym samym numerem."""
    with httpx.Client(transport=httpx.MockTransport(_ksef_odrzuca_otwarcie_sesji)) as klient_ksef:
        with pytest.raises(KsefError):
            wystaw.wystaw(
                cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111",
                tryb="online", srodowisko="test", http=klient_ksef,
            )
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0

    wynik = wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111",
        tryb="offline", srodowisko="test", http=mock_ksef_client,
    )
    assert (wynik.numer, wynik.status) == ("FV/2026/1", "offline")


def test_zerwana_wysylka_zostawia_otwarta_probe_z_numerem_sesji(conn, cfg):
    """Sesja otwarta (referenceNumber SESJA-1), POST faktury pada po odpowiedzi tylko z timeoutem: próba zostaje
    otwarta, a faktura zna numer sesji, po którym KSeF da się odpytać."""
    with httpx.Client(transport=httpx.MockTransport(_ksef_sesja_sesja1_zrywa_wysylke)) as klient_ksef:
        with pytest.raises(httpx.ReadTimeout):
            wystaw.wystaw(
                cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111",
                tryb="online", srodowisko="test", http=klient_ksef,
            )
    proby = conn.execute("SELECT zakonczono_ts FROM proba_wysylki_ksef").fetchall()
    assert [tuple(p) for p in proby] == [(None,)]
    sesja = conn.execute("SELECT ksef_session_ref FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0]
    assert sesja == "SESJA-1"


def test_szkic_wyslany_przez_drugi_proces_nie_daje_sie_nadpisac(conn, cfg, mock_ksef_client):
    """Drugi proces kończy wystawianie między wzięciem szkicu a zapisem treści przez pierwszy."""

    def zbuduj(numer: str):
        if numer == "FV/2026/1":
            conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta', brutto = '777.00' WHERE numer = ?", (numer,))
            conn.commit()
        return _zbuduj_dane(numer)

    with pytest.raises(FakturyError) as blad:
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=zbuduj, rok=2026, nabywca_nip="1111111111", tryb="offline",
            srodowisko="test", http=mock_ksef_client,
        )
    assert blad.value.kod == "faktury.szkic_zajety"
    wiersz = conn.execute("SELECT status, brutto FROM faktura_sprzedazy").fetchall()
    assert [tuple(w) for w in wiersz] == [("przyjeta", "777.00")]


def test_zwykla_faktura_nie_zastepuje_odrzuconej_korekty(conn, cfg, mock_ksef_client):
    wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline",
        srodowisko="test", http=mock_ksef_client,
    )
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona', seria = 'FK', numer = 'FK/2026/1', "
        "koryguje_fakture_id = id, typ_korekty = 1")
    conn.commit()
    with pytest.raises(FakturyError) as blad:
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline",
            srodowisko="test", http=mock_ksef_client, zastepuje_fakture_id=1,
        )
    assert blad.value.kod == "faktury.zastepcza_innej_serii"
    assert "faktury koryguj" in str(blad.value)


def test_brak_certyfikatu_odmawia_przed_numerem_i_bez_proby(conn, cfg, mock_ksef_client):
    """Wysyłka na środowisko demo bez pliku ksef-demo.p12 ma dostać odmowę przed rezerwacją numeru (reguła twarda 8).
    Przed poprawką numer był już zarezerwowany, a odmowa przychodziła dopiero z logowania, więc zostawał szkic.
    Cała faktura ma zostać nietknięta: zero szkiców, zero faktur w bazie, zero prób wysyłki."""
    with pytest.raises(KsefError) as blad:
        wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="online",
            srodowisko="demo", http=mock_ksef_client,
        )
    assert blad.value.kod == "ksef.auth"
    assert numeracja.niedokonczony_szkic(conn, rok=2026) is None
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0


def test_blad_zapisu_upo_po_przyjeciu_nie_przerywa_wystawienia(conn, cfg, mock_ksef_client, monkeypatch):
    """Faktura przyjęta przez KSeF zostaje przyjęta, nawet gdy UPO nie zapisze się na dysk (pełny dysk symulowany
    na `os.replace` tylko dla pliku UPO). Wyjątek nie wychodzi z `wystaw`: wynik niesie ostrzeżenie, a bajty UPO
    czekają w `plik_oczekujacy`. Ręcznie: jedna faktura, zero wierszy dla UPO na dysku, jeden oczekujący zapis."""
    prawdziwy_replace = os.replace

    def pelny_dysk(zrodlo, cel, *args, **kwargs):
        if str(cel).endswith("-UPO.xml"):
            raise OSError(28, "No space left on device")
        return prawdziwy_replace(zrodlo, cel, *args, **kwargs)

    monkeypatch.setattr(os, "replace", pelny_dysk)
    wynik = wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="online",
        srodowisko="test", http=mock_ksef_client,
    )
    assert wynik.status == "przyjeta"
    assert wynik.nr_ksef == _KSEF_NUMBER
    assert wynik.sciezka_upo is None
    assert wynik.ostrzezenie_pliku_upo is not None
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0] == 1


def test_spolka_z_wpisem_pracodawcy_wystawia_bez_potwierdzenia_9a(conn, cfg):
    """Spółka z o.o. nie ma pracodawcy w rozumieniu art. 9a ust. 3 PIT (dotyczy podatnika PIT, a spółka płaci CIT).
    Wpis NIP-u nabywcy w `[podatki] nip_pracodawcow` nie wymusza potwierdzenia i nie blokuje wystawienia.
    Ten sam wpis u JDG dalej zatrzymuje wystawienie przed rezerwacją numeru."""
    wpis = {"nip_pracodawcow": ["1111111111"]}
    spolka = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "firma": {**cfg.dane_surowe["firma"], "forma_prawna": "sp_zoo"},
            "podatki": wpis,
        },
    )
    assert spolka.nip_pracodawcow == []
    wynik = wystaw.wystaw(
        spolka,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        http=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
    )
    assert wynik.numer == "FV/2026/1"

    jdg = Konfiguracja(katalog_glowny=cfg.katalog_glowny, dane_surowe={**cfg.dane_surowe, "podatki": wpis})
    assert jdg.nip_pracodawcow == ["1111111111"]
    with pytest.raises(stop_9a.PodatkiError):
        wystaw.wystaw(
            jdg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            srodowisko="test",
        )


def test_wysylka_online_wewnatrz_cudzej_transakcji_odmawia_przed_pierwszym_zadaniem(conn, cfg):
    """Zamiar wysyłki trwa tylko wtedy, gdy zatwierdza go zewnętrzna transakcja, a nie savepoint. Wewnątrz cudzej
    transakcji zabity proces cofnąłby ślad wysłania, więc wystaw odmawia, zanim wyjdzie choćby jedno żądanie POST."""
    zadania: list[httpx.Request] = []

    def zlicz(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        return _mock_handler(request)

    klient = httpx.Client(transport=httpx.MockTransport(zlicz))
    with transakcja(conn):
        with pytest.raises(KsefError) as blad:
            wystaw.wystaw(
                cfg,
                conn,
                zbuduj_dane=_zbuduj_dane,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=klient,
            )
    assert blad.value.kod == "ksef.wysylka_w_transakcji"
    assert [r for r in zadania if r.method == "POST"] == []
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0


def _ustaw_walute_rachunku_domyslnego(conn, waluta: str | None) -> None:
    conn.execute("UPDATE rachunek_bankowy SET waluta = ? WHERE domyslny = 1", (waluta,))
    conn.commit()


def test_ostrzezenie_waluty_rachunku_pln_przy_fakturze_w_eur_nazywa_obie_waluty(conn):
    """Rachunek domyślny w PLN, faktura w EUR: wydruk pokaże rachunek w PLN, więc ostrzeżenie nazywa obie waluty."""
    _ustaw_walute_rachunku_domyslnego(conn, "PLN")
    ostrzezenie = wystaw.ostrzezenie_waluty_rachunku(conn, "EUR")
    assert ostrzezenie is not None
    assert "PLN" in ostrzezenie and "EUR" in ostrzezenie


def test_ostrzezenie_waluty_rachunku_brak_gdy_waluty_sie_zgadzaja(conn):
    """Rachunek w PLN przy fakturze w PLN: nic do ostrzegania."""
    _ustaw_walute_rachunku_domyslnego(conn, "PLN")
    assert wystaw.ostrzezenie_waluty_rachunku(conn, "PLN") is None


def test_ostrzezenie_waluty_rachunku_bez_waluty_przy_fakturze_obcej_mowi_ze_program_nie_zna_waluty(conn):
    """Rachunek bez zapisanej waluty (NULL to waluta nieznana, nie PLN): przy fakturze w EUR program nie wie, co wydrukuje."""
    _ustaw_walute_rachunku_domyslnego(conn, None)
    ostrzezenie = wystaw.ostrzezenie_waluty_rachunku(conn, "EUR")
    assert ostrzezenie is not None
    assert "EUR" in ostrzezenie
    assert wystaw.ostrzezenie_waluty_rachunku(conn, "PLN") is None


def test_ostrzezenie_przy_koncie_obcym_nie_zapowiada_wydruku_ktorego_wystawienie_nie_zrobi(conn):
    """Rachunek domyślny w EUR przy fakturze w PLN: wystawienie odmawia, bo rachunek w walucie obcej innej niż faktura
    nie wejdzie na wydruk. Ostrzeżenie więc nie może zapowiadać wydruku w EUR. Ma mówić, że wystawienie odmówi i trzeba
    zmienić rachunek domyślny. Na starym kodzie zdanie brzmi „Na wydruku pojawi się rachunek w walucie EUR” i test pada."""
    _ustaw_walute_rachunku_domyslnego(conn, "EUR")
    ostrzezenie = wystaw.ostrzezenie_waluty_rachunku(conn, "PLN")
    assert ostrzezenie is not None
    assert "Na wydruku pojawi się" not in ostrzezenie
    assert "odmówi" in ostrzezenie and "bank rachunek ustaw-domyslny" in ostrzezenie
