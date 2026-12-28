"""Testy `uslugi.faktury.odswiez_wizualizacje` i jej trzech podpięć
(`dokoncz_ksiegowanie`, `dosylka_i_eksportuj`, `rozstrzygnij_probe`/
`rozstrzygnij_probe_recznie`).

KONTEKST: wizualizacja PDF faktury powstawała dotąd DOKŁADNIE RAZ, przy
wystawieniu, z numerem KSeF znanym w tamtej chwili. Faktura wystawiona
offline dostaje numer dopiero przy `ksef dosylka` albo przy rozstrzygnięciu
przerwanej próby, a faktura domykana trybem awarii nr 2
(`dokoncz_ksiegowanie`) nie miała PDF-u wcale — na dysku zostawał dokument
zaprzeczający księdze. `odswiez_wizualizacje` odtwarza `DaneFaktury` z
zapisanego XML, sprawdza strażą round-trip, że odtworzenie odbudowuje
DOKŁADNIE ten sam XML, i dopiero wtedy generuje PDF na nowo — odmowa
zostawia PDF BEZ ZMIAN i nie przerywa operacji księgowej."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from eliczydlo.core import db, dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny


def _skrot_xml_proby(conn: sqlite3.Connection, proba_id: int) -> str:
    """Skrót SHA-256 (base64) XML faktury z próby, tak jak KSeF podaje `invoiceHash` dla naszego dokumentu."""
    sciezka = conn.execute(
        "SELECT f.sciezka_xml FROM proba_wysylki_ksef p JOIN faktura_sprzedazy f ON f.id = p.faktura_id WHERE p.id = ?",
        (proba_id,),
    ).fetchone()[0]
    return base64.b64encode(hashlib.sha256(Path(sciezka).read_bytes()).digest()).decode("ascii")

_NASZ_NIP = "1122003017"


def _cert_mf_b64der() -> str:
    """Certyfikat samopodpisany — treść nie jest weryfikowana przez kod
    pod testem, tylko klucz publiczny do szyfrowania RSA-OAEP klucza
    symetrycznego sesji (patrz identyczny helper w `test_ksef_dosylka.py`)."""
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


def _mock_dosylka_handler(sessref: str, ksef_number: str, uporef: str):
    """Buduje handler `httpx.MockTransport` dla pełnego łańcucha dosyłki
    (uwierzytelnienie + wysyłka + UPO) — wzorzec 1:1 z
    `test_ksef_dosylka.py::_mock_handler`, sparametryzowany numerami, żeby
    dwa testy w tym pliku mogły użyć różnych wartości bez kolizji."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

        if path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "MOCK"})
        if path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200,
                json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "TOK"}},
            )
        if path.endswith("/auth/token/redeem"):
            return httpx.Response(
                200,
                json={
                    "accessToken": {"token": "ACCESS", "validUntil": future},
                    "refreshToken": {"token": "REFRESH", "validUntil": future},
                },
            )
        if path.endswith("/auth/AUTHREF"):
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
            return httpx.Response(200, json={"referenceNumber": sessref})
        if path.endswith(f"/sessions/online/{sessref}/invoices"):
            return httpx.Response(200, json={})
        if path.endswith(f"/sessions/online/{sessref}/close"):
            return httpx.Response(200, json={})
        if path.endswith(f"/sessions/{sessref}/invoices"):
            return httpx.Response(200, json={"invoices": [{"ksefNumber": ksef_number}]})
        if path.endswith(f"/sessions/{sessref}"):
            return httpx.Response(
                200,
                json={
                    "status": {"code": 200, "description": "ok"},
                    "upo": {"pages": [{"referenceNumber": uporef}]},
                },
            )
        if path.endswith(f"/sessions/{sessref}/upo/{uporef}"):
            return httpx.Response(
                200, content=b"<UPO xmlns='mock'>ok</UPO>", headers={"Content-Type": "application/xml"}
            )
        if "/api/search/nip/" in path:
            # Biała lista VAT — `faktury.wystaw` woła ją ZAWSZE,
            # niezależnie od trybu, więc ten sam `http=` mock musi ją
            # obsłużyć, inaczej trafia w prawdziwą sieć zablokowaną w testach.
            return httpx.Response(
                200,
                json={
                    "result": {
                        "requestId": "MOCK-BL-REQUEST",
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
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {path}")

    return handler


class _SesjaMock:
    """Namiastka `ksef.auth.SesjaKSeF` dla ścieżek rozstrzygania — te
    testy sprawdzają odświeżenie wizualizacji, nie łańcuch XAdES."""

    naglowek_autoryzacji = {"Authorization": "Bearer MOCK"}
    #: Realna `SesjaKSeF` niesie to pole od — pusta krotka tu,
    #: ostrzeżenie o sekrecie ma własne testy w `test_ksef_auth.py`.
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()


def _klient_metadanych(faktury: list[dict]) -> httpx.Client:
    """Mock KSeF, który odpowiada WYŁĄCZNIE na zapytanie o metadane —
    identyczny wzorzec co `test_ksef_rozstrzygnij.py::_klient_metadanych`."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/invoices/query/metadata"):
            import json

            cialo = json.loads(request.read())
            assert cialo["subjectType"] == "Subject1"
            return httpx.Response(200, json={"invoices": faktury, "hasMore": False})
        raise AssertionError(
            f"Rozstrzyganie nie miało prawa wysłać {request.method} {request.url.path}"
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Zaksięgowanie przychodu (KPIR) wymaga remanentu początkowego jako
    # pozycji nr 1 księgi roku — bez tego kroku `zaksieguj_przychod`
    # odmawia, zanim testy w ogóle dotrą do wizualizacji.
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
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
            "firma": {"nip": _NASZ_NIP, "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=_NASZ_NIP, nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"
        ),
        nabywca=Podmiot(
            nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


def _zbuduj_dane_mpp(numer: str) -> DaneFaktury:
    """Faktura z jedną pozycją z załącznika 15, brutto > 15 000 zł —
    `czy_mpp_obowiazkowy` (P_18A) zależy tu WPROST od
    `PozycjaFaktury.zalacznik_15`, więc podmiana tej flagi w bazie (bez
    zmiany XML) daje realną niezgodność round-trip do testu odmowy."""
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=_NASZ_NIP, nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"
        ),
        nabywca=Podmiot(
            nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Laptop",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="23",
                zalacznik_15=True,
            ),
        ),
    )


def _mock_biala_lista_handler(request: httpx.Request) -> httpx.Response:
    """Odpowiada WYŁĄCZNIE na białą listę VAT (status 'Czynny') — do
    użycia tam, gdzie KSeF jest zamockowany osobno (monkeypatch) i jedyny
    prawdziwy HTTP, jaki `faktury.wystaw` wykonuje, to krok 3
    orkiestracji (patrz docstring modułu `faktury/wystaw.py`)."""
    if "/api/search/nip/" in request.url.path:
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": "MOCK-BL-REQUEST",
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
        f"Nieoczekiwane zapytanie w mocku białej listy: {request.method} {request.url.path}"
    )


def _przerwij_wysylke_online(cfg, conn, monkeypatch) -> int:
    """Wystawia fakturę online i zabija połączenie w trakcie żądania —
    zostawia otwartą próbę wysyłki (wzorzec z `test_ksef_rozstrzygnij.py`)."""

    def padnij(*a, **k):
        raise httpx.ReadTimeout("połączenie zerwane w trakcie żądania")

    monkeypatch.setattr(faktury_wystaw.ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(padnij))

    with pytest.raises(httpx.ReadTimeout):
        with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
            faktury_wystaw.wystaw(
                cfg,
                conn,
                zbuduj_dane=_zbuduj_dane,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=klient_bl,
            )

    conn.row_factory = sqlite3.Row
    proba = conn.execute("SELECT id FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL").fetchone()
    assert proba is not None
    return int(proba["id"])


def _cofnij_probe(conn: sqlite3.Connection, proba_id: int, godzin: int) -> None:
    znacznik = (datetime.now(timezone.utc) - timedelta(hours=godzin)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    conn.execute("UPDATE proba_wysylki_ksef SET rozpoczeto_ts = ? WHERE id = ?", (znacznik, proba_id))


def _podmien_generuj_pdf_spy(monkeypatch) -> list[dict]:
    """Podmienia `wizualizacja.generuj_pdf` w przestrzeni nazw
    `eliczydlo.uslugi.faktury` na SZPIEGA, który zapisuje argumenty
    wywołania (w tym `nr_ksef`) i DALEJ WOŁA PRAWDZIWĄ funkcję — dzięki
    temu test sprawdza jednocześnie, z jakim numerem KSeF poszła
    generacja, ORAZ że PDF realnie powstaje na dysku."""
    oryginal = uslugi_faktury.wizualizacja.generuj_pdf
    wywolania: list[dict] = []

    def _spy(dane, xml_bytes, *, srodowisko, nr_ksef, sciezka_wyjsciowa, marka=None,
             offline=False, kod_ii=None):
        wywolania.append({"nr_ksef": nr_ksef, "sciezka_wyjsciowa": sciezka_wyjsciowa, "srodowisko": srodowisko})
        return oryginal(dane, xml_bytes, srodowisko=srodowisko, nr_ksef=nr_ksef,
                        sciezka_wyjsciowa=sciezka_wyjsciowa, marka=marka,
                        offline=offline, kod_ii=kod_ii)

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", _spy)
    return wywolania


@pytest.fixture(autouse=True)
def _certyfikat_offline(monkeypatch):
    """Faktury offline w tym pliku mają certyfikat do KOD II, bo bez niego PDF
    offline bez numeru KSeF nie powstaje. Wariant bez certyfikatu jest w
    osobnym teście poniżej."""
    certyfikat = CertyfikatOffline(klucz=ec.generate_private_key(ec.SECP256R1()), numer_seryjny="5EF1A2B3")
    monkeypatch.setattr(uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda cfg, srodowisko: certyfikat)


def test_offline_bez_certyfikatu_wystawienie_bez_pdf_a_odswiezenie_odmawia(cfg, conn, monkeypatch, kontekst):
    """Brak certyfikatu offline nie blokuje wystawienia, tylko wstrzymuje PDF:
    pole PDF jest puste, a odświeżenie przed dosyłką odmawia z powodem."""
    monkeypatch.setattr(uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda cfg, srodowisko: None)

    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )

    assert wynik.wystawienie.status == "offline"
    assert wynik.sciezka_pdf is None
    faktura_id = wynik.wystawienie.faktura_id
    assert conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] is None

    odswiezenie = uslugi_faktury.odswiez_wizualizacje(cfg, conn, faktura_id)
    assert odswiezenie.zapisano is False
    assert "KOD II" in odswiezenie.powod_odmowy


# ---------------------------------------------------------------------------
# 1. Dosyłka faktury offline — PDF odświeżony numerem nadanym PRZY DOSYŁCE.
# ---------------------------------------------------------------------------


def test_dosylka_odswieza_pdf_numerem_ksef_nadanym_przy_dosylce(cfg, conn, monkeypatch, kontekst):
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)

    # Tryb offline nie dotyka KSeF, ale `bialalista.sprawdz` jest krokiem
    # 3 orkiestracji NIEZALEŻNIE od trybu — wciąż trzeba podstawić `http`.
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik_wystawienia = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    assert wynik_wystawienia.wystawienie.nr_ksef is None
    pdf_przed = wynik_wystawienia.sciezka_pdf.read_bytes()
    # PDF pierwotny poszedł z generacji BEZ numeru KSeF — właśnie ten stan
    # ma zostać odświeżony.
    assert wywolania[-1]["nr_ksef"] is None

    handler = _mock_dosylka_handler("WIZ-DOSYLKA-SESJA", "WIZ-DOSYLKA-KSEF-0001", "WIZ-DOSYLKA-UPO")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst, srodowisko="test", http=client)

    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.dosylka.nr_ksef == "WIZ-DOSYLKA-KSEF-0001"
    assert pozycja.wizualizacja.zapisano is True
    assert pozycja.wizualizacja.powod_odmowy is None
    assert pozycja.wizualizacja.sciezka == wynik_wystawienia.sciezka_pdf

    # Druga generacja (odświeżenie) poszła z numerem NADANYM PRZY DOSYŁCE,
    # nie z None.
    assert wywolania[-1]["nr_ksef"] == "WIZ-DOSYLKA-KSEF-0001"

    pdf_po = wynik_wystawienia.sciezka_pdf.read_bytes()
    assert pdf_po != pdf_przed

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (wynik_wystawienia.wystawienie.faktura_id,)
    ).fetchone()
    assert wiersz["sciezka_pdf"] == str(wynik_wystawienia.sciezka_pdf)


# ---------------------------------------------------------------------------
# 2 i 3. Rozstrzygnięcie przerwanej próby — "doszła" odświeża, "nie doszła" nic nie robi.
# ---------------------------------------------------------------------------


def test_rozstrzygniecie_doszla_odswieza_pdf_numerem_ksef(cfg, conn, monkeypatch, kontekst):
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    conn.row_factory = sqlite3.Row
    faktura_id = int(
        conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()["faktura_id"]
    )
    sciezka_pdf_przed = conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()["sciezka_pdf"]
    assert sciezka_pdf_przed is None  # `wystaw` niski poziom nie generuje PDF w ogóle.

    with _klient_metadanych(
        [{"invoiceNumber": "FV/2026/1", "ksefNumber": "WIZ-ROZSTRZYGNIJ-KSEF-1", "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_xml_proby(conn, proba_id)}]
    ) as klient:
        wynik = uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, kontekst=kontekst, http=klient)

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.wizualizacja.zapisano is True
    assert wynik.wizualizacja.powod_odmowy is None
    assert wywolania[-1]["nr_ksef"] == "WIZ-ROZSTRZYGNIJ-KSEF-1"

    wiersz = conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    assert wiersz["sciezka_pdf"] is not None
    from pathlib import Path

    sciezka = Path(wiersz["sciezka_pdf"])
    assert sciezka.is_file()
    assert sciezka.stat().st_size > 0
    assert wynik.wizualizacja.sciezka == sciezka


def test_rozstrzygniecie_nie_doszla_nie_odswieza_niczego(cfg, conn, monkeypatch, kontekst):
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)

    with _klient_metadanych([]) as klient:
        wynik = uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, kontekst=kontekst, http=klient)

    assert wynik.rozstrzygniecie.wynik == "nie_doszla"
    assert wynik.wizualizacja.zapisano is False
    assert wynik.wizualizacja.powod_odmowy is None
    assert wynik.wizualizacja.sciezka is None
    # Nie ma czego odświeżać — generacja PDF nie miała prawa się zdarzyć.
    assert wywolania == []


#: Ręczne rozstrzygnięcie przyjmuje tylko 35 znaków z NIP-em sprzedawcy i poprawną sumą kontrolną.
_NR_KSEF_RECZNY = "1122003017-20260825-ABCDEF000000-A1"


def test_reczne_rozstrzygniecie_doszla_odswieza_pdf_numerem_ksef(cfg, conn, monkeypatch, kontekst):
    """Droga ręczna (`rozstrzygnij_probe_recznie`) ma własne wywołanie odświeżenia PDF, niezależne
    od `rozstrzygnij_probe`. Bez tego wywołania PDF po ręcznym uznaniu za wysłaną nie dostaje numeru
    KSeF. Test sprawdza numer przekazany do generacji i ścieżkę zapisaną w bazie."""
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    conn.row_factory = sqlite3.Row
    faktura_id = int(
        conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()["faktura_id"]
    )
    assert conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()["sciezka_pdf"] is None

    wynik = uslugi_ksef.rozstrzygnij_probe_recznie(
        cfg,
        conn,
        proba_id,
        kontekst=kontekst,
        doszla=True,
        uzasadnienie="Numer odczytany w aplikacji KSeF.",
        nr_ksef=_NR_KSEF_RECZNY,
        potwierdzono=True,
    )

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.wizualizacja.zapisano is True
    assert wynik.wizualizacja.powod_odmowy is None
    assert wywolania[-1]["nr_ksef"] == _NR_KSEF_RECZNY

    wiersz = conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    assert wiersz["sciezka_pdf"] == str(wynik.wizualizacja.sciezka)
    assert wynik.wizualizacja.sciezka.is_file()
    assert wynik.wizualizacja.sciezka.stat().st_size > 0


def test_reczne_rozstrzygniecie_z_bledem_pdf_zwraca_odmowe_zamiast_wyjatku(cfg, conn, monkeypatch, kontekst):
    """Ręczne uznanie próby za doszłą zamyka próbę, zanim powstaje PDF. Błąd generacji (`OSError`) nie może wyjść
    wyjątkiem z już zamkniętej próby: wynik niesie powód odmowy, a dziennik zapisuje ślad do dokończenia.

    Ręcznie: jedna próba, PDF pada, więc `powod_odmowy` jest niepusty i jest jeden wpis `nie_dokonczono`.
    Na starym kodzie `OSError` wychodzi z `rozstrzygnij_probe_recznie`, a próba jest już zamknięta."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    def generuj_pdf_pada(*args, **kwargs):
        raise OSError("Brak miejsca na dysku")

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", generuj_pdf_pada)

    wynik = uslugi_ksef.rozstrzygnij_probe_recznie(
        cfg,
        conn,
        proba_id,
        kontekst=kontekst,
        doszla=True,
        uzasadnienie="Numer odczytany w aplikacji KSeF.",
        nr_ksef=_NR_KSEF_RECZNY,
        potwierdzono=True,
    )

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.wizualizacja.powod_odmowy
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_dosylka_ksef.nie_dokonczono'"
    ).fetchone()[0] == 1


# ---------------------------------------------------------------------------
# 4. dokoncz_ksiegowanie dla faktury bez PDF-u (tryb awarii nr 2).
# ---------------------------------------------------------------------------


def test_dosylka_przerwana_po_numerze_ksef_da_sie_dokonczyc(cfg, conn, monkeypatch, kontekst, tmp_path):
    """Dosyłka przerwana po nadaniu numeru KSeF (eksport KPiR przerwany w `_uzupelnij_kolumne3`) zostawia fakturę
    'przyjeta' z numerem i kolumną 3, ale bez PDF-u z numerem i bez eksportu. Przerwanie nie zapisuje śladą, więc
    `faktury.dokoncz_ksiegowanie` nie widzi tej faktury (`brak_niedokonczonego_ksiegowania`). Po poprawce ślad
    `do_domkniecia` zostaje w dzienniku i dokończenie dopisuje PDF z numerem KSeF oraz eksport z numerem KSeF w kolumnie 3.

    Ręcznie: eksport przerwany `KeyboardInterrupt`, więc pliku CSV nie ma numeru KSeF. Po dokończeniu numer jest."""
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik_wystawienia = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    faktura_id = wynik_wystawienia.wystawienie.faktura_id
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    assert b"WIZ-DOSYLKA-KSEF-0001" not in plik.read_bytes()

    def eksport_przerwany(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(uslugi_ksef, "eksportuj_po_zmianie", eksport_przerwany)
    handler = _mock_dosylka_handler("WIZ-DOSYLKA-SESJA", "WIZ-DOSYLKA-KSEF-0001", "WIZ-DOSYLKA-UPO")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KeyboardInterrupt):
            uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst, srodowisko="test", http=client)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert (wiersz["status"], wiersz["nr_ksef"]) == ("przyjeta", "WIZ-DOSYLKA-KSEF-0001")
    assert b"WIZ-DOSYLKA-KSEF-0001" not in plik.read_bytes()

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.wizualizacja.zapisano is True
    assert wynik.wizualizacja.powod_odmowy is None
    assert wynik.wizualizacja.sciezka is not None and wynik.wizualizacja.sciezka.is_file()
    assert plik in wynik.eksport
    assert b"WIZ-DOSYLKA-KSEF-0001" in plik.read_bytes()


def test_dokoncz_ksiegowanie_generuje_pdf_ktorego_wczesniej_nie_bylo(cfg, conn, kontekst):
    """Faktura wystawiona przez `faktury.wystaw` NISKIEGO POZIOMU (z
    pominięciem `uslugi.faktury.wystaw_i_zaksieguj`) odpowiada dokładnie
    stanowi po trybie awarii nr 2: wysłana do KSeF, ale bez PDF-u i bez
    zapisów po stronie ksiąg. `generuj_pdf` NIE jest tu podmieniany —
    ten test dowodzi, że prawdziwa generacja PDF działa i plik realnie
    powstaje na dysku."""

    def mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        if path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "MOCK"})
        if path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200, json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "TOK"}}
            )
        if path.endswith("/auth/token/redeem"):
            return httpx.Response(
                200,
                json={
                    "accessToken": {"token": "ACCESS", "validUntil": future},
                    "refreshToken": {"token": "REFRESH", "validUntil": future},
                },
            )
        if path.endswith("/auth/AUTHREF"):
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
            return httpx.Response(200, json={"referenceNumber": "DK-SESJA"})
        if path.endswith("/sessions/online/DK-SESJA/invoices"):
            return httpx.Response(200, json={})
        if path.endswith("/sessions/online/DK-SESJA/close"):
            return httpx.Response(200, json={})
        if path.endswith("/sessions/DK-SESJA/invoices"):
            return httpx.Response(200, json={"invoices": [{"ksefNumber": "DK-KSEF-0001"}]})
        if path.endswith("/sessions/DK-SESJA"):
            return httpx.Response(
                200, json={"status": {"code": 200, "description": "ok"}, "upo": {"pages": [{"referenceNumber": "DK-UPO"}]}}
            )
        if path.endswith("/sessions/DK-SESJA/upo/DK-UPO"):
            return httpx.Response(200, content=b"<UPO xmlns='mock'>ok</UPO>", headers={"Content-Type": "application/xml"})
        if "/api/search/nip/" in path:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "requestId": "MOCK-BL-REQUEST",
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
        raise AssertionError(f"Nieoczekiwane zapytanie: {request.method} {path}")

    with httpx.Client(transport=httpx.MockTransport(mock_handler)) as klient:
        wynik_wystawienia = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=klient,
        )
    assert wynik_wystawienia.status == "przyjeta"

    conn.row_factory = sqlite3.Row
    wiersz_przed = conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (wynik_wystawienia.faktura_id,)
    ).fetchone()
    assert wiersz_przed["sciezka_pdf"] is None

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, wynik_wystawienia.faktura_id, kontekst=kontekst)

    assert wynik.wizualizacja.zapisano is True
    assert wynik.wizualizacja.powod_odmowy is None
    assert wynik.wizualizacja.sciezka is not None
    assert wynik.wizualizacja.sciezka.is_file()
    assert wynik.wizualizacja.sciezka.stat().st_size > 0

    wiersz_po = conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (wynik_wystawienia.faktura_id,)
    ).fetchone()
    assert wiersz_po["sciezka_pdf"] == str(wynik.wizualizacja.sciezka)


# ---------------------------------------------------------------------------
# 5. Odmowa — odtworzenie niepewne (P_18A niezgodne z flagą w bazie).
# ---------------------------------------------------------------------------


def test_odmowa_gdy_flaga_zalacznika_15_niezgodna_z_xml_nie_zmienia_pdf(cfg, conn, monkeypatch, kontekst):
    """Podmiana `zalacznik_15` w bazie BEZ zmiany zapisanego XML psuje
    round-trip: XML ma zapisane `P_18A=1` (MPP obowiązkowy, brutto >
    15 000 zł), a odtworzenie z bazy dałoby teraz `P_18A=2`. Straż
    `sprawdz_odtworzenie` musi to wyłapać i ODMÓWIĆ, zamiast podmienić
    PDF na niepewny — operacja księgowa (tu: dosyłka) mimo to kończy się
    powodzeniem."""
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)

    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik_wystawienia = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane_mpp,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    faktura_id = wynik_wystawienia.wystawienie.faktura_id
    pdf_przed = wynik_wystawienia.sciezka_pdf.read_bytes()

    # Uszkodzenie stanu: flaga w bazie przestaje zgadzać się z tym, co
    # jest zapisane w XML (który zostaje NIETKNIĘTY).
    conn.execute("UPDATE pozycja_faktury_sprzedazy SET zalacznik_15 = 0 WHERE faktura_id = ?", (faktura_id,))
    wywolania_przed_dosylka = len(wywolania)

    handler = _mock_dosylka_handler("WIZ-ODMOWA-SESJA", "WIZ-ODMOWA-KSEF-0001", "WIZ-ODMOWA-UPO")
    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        # Operacja NIE rzuca wyjątku — odmowa wizualizacji nie przerywa
        # dosyłki.
        pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst, srodowisko="test", http=klient)

    assert len(pozycje) == 1
    pozycja = pozycje[0]
    # Dosyłka i uzupełnienie kolumny 3 KPIR poszły normalnie — numer KSeF
    # faktura DOSTAŁA.
    assert pozycja.dosylka.nr_ksef == "WIZ-ODMOWA-KSEF-0001"

    assert pozycja.wizualizacja.zapisano is False
    assert pozycja.wizualizacja.powod_odmowy
    assert "nie odtworzono" in pozycja.wizualizacja.powod_odmowy.lower()
    assert pozycja.wizualizacja.sciezka == wynik_wystawienia.sciezka_pdf

    # Generacja PDF nie została wywołana PONOWNIE — odmowa jest PRZED nią
    # (jedyny wpis w `wywolania` to pierwotna generacja przy wystawieniu).
    assert len(wywolania) == wywolania_przed_dosylka

    pdf_po = wynik_wystawienia.sciezka_pdf.read_bytes()
    assert pdf_po == pdf_przed


# ---------------------------------------------------------------------------
# 6. Odmowa — brak sciezka_xml / plik XML usunięty z dysku.
# ---------------------------------------------------------------------------


def test_odmowa_gdy_brak_sciezki_xml_w_bazie(cfg, conn, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = NULL WHERE id = ?", (wynik.faktura_id,))

    rezultat = uslugi_faktury.odswiez_wizualizacje(cfg, conn, wynik.faktura_id)

    assert rezultat.zapisano is False
    assert rezultat.sciezka is None
    assert rezultat.powod_odmowy
    assert "nie ma zapisanego xml" in rezultat.powod_odmowy.lower()


def test_odmowa_gdy_plik_xml_usuniety_z_dysku(cfg, conn, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    assert wynik.sciezka_xml.is_file()
    wynik.sciezka_xml.unlink()

    rezultat = uslugi_faktury.odswiez_wizualizacje(cfg, conn, wynik.faktura_id)

    assert rezultat.zapisano is False
    assert rezultat.sciezka is None
    assert rezultat.powod_odmowy
    assert "nie istnieje" in rezultat.powod_odmowy.lower()


def test_odmowa_gdy_obraz_marki_zniknal_to_wynik_nie_wyjatek(cfg, conn, kontekst):
    """Odświeżenie biegnie po krokach KSeF (np. w pętli dosyłki): brak
    pliku z [faktura] ma dać odmowę z powodem, a nie wyjątek."""
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    cfg_bez_logo = dataclasses.replace(
        cfg, dane_surowe={**cfg.dane_surowe, "faktura": {"logo": "marka/nie-ma.png"}}
    )

    rezultat = uslugi_faktury.odswiez_wizualizacje(cfg_bez_logo, conn, wynik.faktura_id)

    assert rezultat.zapisano is False
    assert rezultat.powod_odmowy
    assert "[faktura] logo" in rezultat.powod_odmowy
    assert "BEZ ZMIAN" in rezultat.powod_odmowy


# ---------------------------------------------------------------------------
# Środowisko odświeżenia bierze się z zapisu faktury, nie z domyślnego configu.
# ---------------------------------------------------------------------------


def test_odswiezenie_offline_idzie_na_srodowisku_zapisanym_przy_wystawieniu(cfg, conn, monkeypatch, kontekst):
    """Domyślne z configu to `test`, a faktura offline jest wystawiona na `prod`: stopka i KOD II
    idą ze środowiskiem, na które faktura trafi przy dosyłce, a nie z domyślnego."""
    assert cfg.ksef_srodowisko_domyslne == "test"
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            srodowisko="prod",
            http=klient_bl,
        )
    faktura_id = wynik.wystawienie.faktura_id
    assert conn.execute("SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "prod"

    liczba_przed = len(wywolania)
    odswiezenie = uslugi_faktury.odswiez_wizualizacje(cfg, conn, faktura_id)

    assert odswiezenie.zapisano is True
    assert len(wywolania) == liczba_przed + 1
    assert wywolania[-1]["srodowisko"] == "prod"


def test_odswiezenie_odmawia_gdy_nie_wiadomo_w_jakim_srodowisku(cfg, conn, monkeypatch, kontekst):
    """Faktura offline bez zapisanego środowiska (wiersz sprzed migracji 0277) nie dostaje PDF-u
    na domyślnym środowisku z configu: odmowa z powodem i bez generacji."""
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    faktura_id = wynik.wystawienie.faktura_id
    conn.execute("UPDATE faktura_sprzedazy SET srodowisko_offline = NULL WHERE id = ?", (faktura_id,))

    liczba_przed = len(wywolania)
    odswiezenie = uslugi_faktury.odswiez_wizualizacje(cfg, conn, faktura_id)

    assert odswiezenie.zapisano is False
    assert "w którym środowisku" in odswiezenie.powod_odmowy
    assert len(wywolania) == liczba_przed


def test_odswiezenie_faktury_wyslanej_online_nie_odsyla_do_srodowiska_offline(cfg, conn, monkeypatch, kontekst):
    """Faktura wysłana online bez zapisanego środowiska nie ma w programie drogi przez `ksef srodowisko-offline`,
    bo to polecenie przyjmuje tylko faktury w statusie 'offline'. Odmowa ma powiedzieć to wprost, a nie kazać je
    uruchomić."""
    wywolania = _podmien_generuj_pdf_spy(monkeypatch)
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    faktura_id = wynik.wystawienie.faktura_id
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', tryb_wystawienia = 'online', srodowisko_offline = NULL "
        "WHERE id = ?",
        (faktura_id,),
    )

    liczba_przed = len(wywolania)
    odswiezenie = uslugi_faktury.odswiez_wizualizacje(cfg, conn, faktura_id)

    assert odswiezenie.zapisano is False
    assert "Ustal je poleceniem" not in odswiezenie.powod_odmowy
    assert "przyjmuje tylko faktury w statusie 'offline'" in odswiezenie.powod_odmowy
    assert len(wywolania) == liczba_przed


def _zaleglosc_z_wystawienia(conn, faktura_id):
    """Eksport KPiR padł przy wystawieniu: w dzienniku jest `nie_dokonczono`, a faktura czeka na domknięcie."""
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="faktura_dekretacja.nie_dokonczono",
            encja="faktura_sprzedazy",
            encja_id=faktura_id,
            dane_po={"faktura_id": faktura_id},
        )


def _liczba_wpisow(conn, operacja, faktura_id):
    return conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja_id = ?", (operacja, faktura_id)
    ).fetchone()[0]


def test_domkniecie_bez_eksportu_nie_kasuje_zaleglosci_z_wystawienia(cfg, conn, monkeypatch):
    """Spółka: kolumna 3 idzie bez eksportu KPiR, więc taka dosyłka nie domyka księgi. Przy zaległości z wystawienia
    (`nie_dokonczono`) wpis `domkniete` byłby nieprawdziwy: `dokoncz_ksiegowanie` przestaje widzieć fakturę, a eksport
    zostaje nieaktualny. Przed poprawką wpis powstawał i faktura znikała z braków.

    Ręcznie: jedna zaległość z wystawienia, bieg bez eksportu, więc `domkniete` 0 i faktura nadal w brakach."""
    _zaleglosc_z_wystawienia(conn, 7)
    monkeypatch.setattr(uslugi_ksef, "_uzupelnij_kolumne3", lambda *a, **k: uslugi_ksef.UzupelnienieKolumny3())
    monkeypatch.setattr(
        uslugi_ksef, "odswiez_pdf_po_zatwierdzeniu", lambda *a, **k: uslugi_ksef.OdswiezenieWizualizacji()
    )

    uslugi_ksef._domknij_po_numerze_ksef(cfg, conn, faktura_id=7, nr_ksef="KSEF-7")

    assert _liczba_wpisow(conn, "faktura_dosylka_ksef.domkniete", 7) == 0
    assert 7 in uslugi_faktury.braki_po_zatwierdzeniu(conn, [7])


def test_domkniecie_z_eksportem_zamyka_zaleglosc_z_wystawienia(cfg, conn, monkeypatch, tmp_path):
    """Ten sam przypadek, ale bieg wykonuje eksport KPiR: eksport zamyka zaległość, więc `domkniete` powstaje i faktura
    znika z braków.

    Ręcznie: eksport w tym biegu daje zamknięcie, więc jeden wpis `domkniete` i brak zaległości."""
    _zaleglosc_z_wystawienia(conn, 7)
    eksport = tmp_path / "kpir-2026.csv"
    monkeypatch.setattr(
        uslugi_ksef,
        "_uzupelnij_kolumne3",
        lambda *a, **k: uslugi_ksef.UzupelnienieKolumny3(uzupelniono_teraz=True, kpir_wpis_id=1, eksport=[eksport]),
    )
    monkeypatch.setattr(
        uslugi_ksef, "odswiez_pdf_po_zatwierdzeniu", lambda *a, **k: uslugi_ksef.OdswiezenieWizualizacji()
    )

    uslugi_ksef._domknij_po_numerze_ksef(cfg, conn, faktura_id=7, nr_ksef="KSEF-7")

    assert _liczba_wpisow(conn, "faktura_dosylka_ksef.domkniete", 7) == 1
    assert 7 not in uslugi_faktury.braki_po_zatwierdzeniu(conn, [7])


def test_domkniecie_bez_zaleglosci_zapisuje_domkniete_jak_dotad(cfg, conn, monkeypatch):
    """Strażnik: faktura bez wcześniejszej zaległości po zwykłym domknięciu (bez eksportu) dostaje `domkniete` jak
    dotąd. Ta ścieżka przed poprawką przechodziła i po niej też ma przechodzić.

    Ręcznie: brak zaległości, więc jeden wpis `domkniete`."""
    monkeypatch.setattr(uslugi_ksef, "_uzupelnij_kolumne3", lambda *a, **k: uslugi_ksef.UzupelnienieKolumny3())
    monkeypatch.setattr(
        uslugi_ksef, "odswiez_pdf_po_zatwierdzeniu", lambda *a, **k: uslugi_ksef.OdswiezenieWizualizacji()
    )

    uslugi_ksef._domknij_po_numerze_ksef(cfg, conn, faktura_id=8, nr_ksef="KSEF-8")

    assert _liczba_wpisow(conn, "faktura_dosylka_ksef.domkniete", 8) == 1
