"""Test inwariantu z: PO KAŻDEJ mutacji księgi
powstaje eksport audytowy. Wcześniej pilnowała tego wyłącznie
dyscyplina wywołań w `eliczydlo/__main__.py` (`_eksportuj_po_zmianie`
wołane osobno z każdego polecenia CLI) — po  pilnuje tego warstwa
`eliczydlo.uslugi`: każda funkcja przypadku użycia sama kończy się
eksportem, więc wywołujący (CLI, przyszłe GUI) nie może o tym zapomnieć.

Każdy test woła WYŁĄCZNIE funkcję przypadku użycia z `eliczydlo.uslugi`
(nigdy CLI/`main`) i weryfikuje, że plik eksportu na dysku FAKTYCZNIE
się zmienił — treść przed i po, na bazie i katalogu eksportu w
`tmp_path` (nigdy `dane/eliczydlo.db` ani `dane/eksport/`)."""

from __future__ import annotations

import base64
import csv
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

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, REPO_ROOT, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

_SESSREF = "USLUGI-SESJA-1"
_UPOREF = "USLUGI-UPO-1"
_KSEF_NUMBER = "USLUGI-KSEF-0001"
_BL_REQUEST_ID = "USLUGI-BL-REQUEST-1"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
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
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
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


def _wstaw_fakture_zakupu(conn, *, faktura_id: int = 1) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'NR-KSEF-ZAKUP-1', 'FV/ZAKUP/1', '1112223344', 'Dostawca Testowy',
                  '1122003017', '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  1000.00, 230.00, 1230.00, 'PLN', 'zakup.xml', 'ok')
        """,
        (faktura_id,),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()


def _zbuduj_dane_offline(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip="1122003017",
            nazwa="kowalski.example Jan Kowalski",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"
            ),
        ),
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


def _mock_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    if path.endswith("/auth/challenge"):
        return httpx.Response(200, json={"challenge": "MOCK"})
    if path.endswith("/auth/xades-signature"):
        return httpx.Response(200, json={"referenceNumber": "AUTHREF", "authenticationToken": {"token": "TOK"}})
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
            json=[{"usage": ["SymmetricKeyEncryption"], "validFrom": "2026-01-01T00:00:00Z", "certificate": _cert_mf_b64der()}],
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
            200, json={"status": {"code": 200, "description": "ok"}, "upo": {"pages": [{"referenceNumber": _UPOREF}]}}
        )
    if path.endswith(f"/sessions/{_SESSREF}/upo/{_UPOREF}"):
        return httpx.Response(200, content=b"<UPO xmlns='mock'>ok</UPO>", headers={"Content-Type": "application/xml"})
    if "/api/search/nip/" in path:
        # Biała lista VAT — `faktury.wystaw` woła ją ZAWSZE, niezależnie
        # od trybu (`online`/`offline`), więc ten sam `http=` mock musi ją
        # obsłużyć, inaczej trafia w prawdziwą sieć zablokowaną w testach.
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
    raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {path}")


def test_zapisz_remanent_i_eksportuj_tworzy_plik_eksportu(cfg, conn, tmp_path, kontekst):
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    assert not plik.exists()

    wynik = uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )

    assert plik.is_file()
    assert plik in wynik.eksport
    assert wynik.wpis_id is not None


def test_zaksieguj_zakup_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()
    mtime_przed = plik.stat().st_mtime_ns

    _wstaw_fakture_zakupu(conn)
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, 1, miesiac="2026-08", kolumna_kosztu="15", kontekst=kontekst
    )

    tresc_po = plik.read_bytes()
    assert wynik.wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert tresc_po != tresc_przed
    assert plik.stat().st_mtime_ns >= mtime_przed
    assert plik in wynik.eksport


def test_zaksieguj_przychod_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()

    wynik = uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Test przychodu",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
        kontekst=kontekst,
    )

    tresc_po = plik.read_bytes()
    assert wynik.wpis_id is not None
    assert tresc_po != tresc_przed
    assert plik in wynik.eksport


def test_zamknij_miesiac_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Test przychodu",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
        kontekst=kontekst,
    )

    plik = tmp_path / "eksport" / "zamkniecia.csv"
    assert plik.is_file()
    tresc_przed = plik.read_bytes()

    eksport = uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-08", kontekst=kontekst)

    tresc_po = plik.read_bytes()
    assert tresc_po != tresc_przed
    assert plik in eksport


def test_wystaw_i_zaksieguj_offline_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    # Tryb offline nie dotyka KSeF, ale `bialalista.sprawdz` jest krokiem
    # 3 orkiestracji NIEZALEŻNIE od trybu (patrz docstring modułu
    # `faktury/wystaw.py`), więc wciąż trzeba podstawić `http`.
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane_offline,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            kontekst=kontekst,
            http=client,
        )

    tresc_po = plik.read_bytes()
    assert wynik.wystawienie.status == "offline"
    assert wynik.kpir_wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert tresc_po != tresc_przed
    assert plik in wynik.eksport


def test_dosylka_i_eksportuj_zmienia_plik_eksportu_po_uzupelnieniu_kolumny3(cfg, conn, tmp_path, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik_wystawienia = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane_offline,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            kontekst=kontekst,
            http=klient_wystawienia,
        )
    assert wynik_wystawienia.wystawienie.nr_ksef is None

    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()
    assert b"USLUGI-KSEF" not in tresc_przed

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, srodowisko="test", http=client, kontekst=kontekst)

    assert len(pozycje) == 1
    assert pozycje[0].uzupelniono_teraz is True
    assert pozycje[0].dosylka.nr_ksef == _KSEF_NUMBER

    tresc_po = plik.read_bytes()
    assert tresc_po != tresc_przed
    assert _KSEF_NUMBER.encode() in tresc_po
    assert plik in pozycje[0].eksport


# --- ten sam inwariant dla kompozycji dołożonych później ---


def test_zapisz_remanent_koncowy_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "remanenty.csv"
    tresc_przed = plik.read_bytes()

    wynik = uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("800.00"), kontekst=kontekst
    )

    assert plik.read_bytes() != tresc_przed
    assert plik in wynik.eksport
    assert wynik.remanent_id is not None


def test_zamknij_rok_i_eksportuj_tworzy_eksport_zamkniec_rocznych(cfg, conn, tmp_path, kontekst):
    from eliczydlo.kpir import zamkniecie as kpir_zamkniecie

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("800.00"), kontekst=kontekst
    )
    for miesiac_nr in range(7, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")

    plik_roczny = tmp_path / "eksport" / "zamkniecia-roczne.csv"
    assert not plik_roczny.exists()

    wynik = uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, 2026, kontekst=kontekst)

    assert plik_roczny.is_file()
    assert plik_roczny in wynik.eksport
    # Osobny plik od zamknięć miesięcznych — obydwa muszą istnieć.
    assert (tmp_path / "eksport" / "zamkniecia.csv").is_file()
    # Znak korekty remanentowej (art. 24 ust. 2 ustawy o PIT): nadwyżka
    # remanentu końcowego nad początkowym POWIĘKSZA dochód.
    assert wynik.dochod_roczny == Decimal("800.00")


def test_zaksieguj_odpis_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    """ `srodki_trwale.zaksieguj_odpis` pisał wprost do
    `kpir_wpis` BEZ eksportu audytowego (patrz docstring
    `uslugi.kpir.zaksieguj_odpis_i_eksportuj`) — jedyna mutacja księgi w
    programie, która łamała ten inwariant, dopóki CLI nie miała żadnego
    polecenia jej wołającego. Ta kompozycja zamyka lukę."""
    from eliczydlo.kpir import srodki_trwale

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()

    wynik = uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek_id, "2026-08", kontekst=kontekst)

    tresc_po = plik.read_bytes()
    assert wynik.kpir_wpis_id is not None
    assert tresc_po != tresc_przed
    assert plik in wynik.eksport


def test_blad_eksportu_po_imporcie_mt940_zostaje_ostrzezeniem(cfg, conn, kontekst, monkeypatch):
    """Eksport idzie po commicie importu. Jego błąd nie cofa importu i nie leci jako wyjątek: wyciąg jest już
    w bazie, a adapter przy wyjątku kasuje kopię oryginału. Błąd wraca jako ostrzeżenie w udanym wyniku."""
    from eliczydlo.uslugi import bank as uslugi_bank

    def _brak_miejsca(cfg, conn, lata=None):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", _brak_miejsca)
    zrodlo = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"

    wynik = uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, zrodlo, kontekst=kontekst)

    assert len(wynik.zaimportowane) == 20
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 20
    assert wynik.eksport == []
    assert "brak miejsca na dysku" in wynik.ostrzezenie_eksportu


def test_blad_eksportu_po_imporcie_csv_zostaje_ostrzezeniem(cfg, conn, tmp_path, kontekst, monkeypatch):
    """To samo dla wyciągu CSV: pozycje z pliku są w bazie, a błąd zapisu eksportu jest ostrzeżeniem."""
    from eliczydlo.uslugi import bank as uslugi_bank
    from tests.test_bank_csv import CSV_DOMYSLNY

    def _brak_miejsca(cfg, conn, lata=None):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", _brak_miejsca)
    plik = tmp_path / "wyciag.csv"
    plik.write_text(CSV_DOMYSLNY, encoding="utf-8")

    wynik = uslugi_bank.importuj_csv_i_eksportuj(
        cfg, conn, plik, kontekst=kontekst, rachunek_wlasny="PL61109010140000071219812874"
    )

    assert len(wynik.zaimportowane) == 2
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2
    assert wynik.eksport == []
    assert "brak miejsca na dysku" in wynik.ostrzezenie_eksportu


def test_zatwierdz_dopasowanie_z_bledem_pliku_eksportu_zostaje_ostrzezeniem(cfg, conn, kontekst, monkeypatch):
    """Przypisanie jest już zapisane, gdy plik eksportu nie daje się napisać. Błąd wraca jako ostrzeżenie."""
    from eliczydlo.bank import eksport as bank_eksport
    from eliczydlo.bank import model as bank_model
    from eliczydlo.uslugi import bank as uslugi_bank
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

    def _plik_zablokowany(conn, rok, sciezka):
        raise PermissionError("plik otwarty w arkuszu")

    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
    conn.commit()
    bank_model.importuj(
        conn,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty="2026-09-01",
                kwota=Decimal("1230.00"),
                opis="Zaplata FV/2026/1",
                zrodlo_pliku="wyciag.csv",
                typ_zrodla="csv",
            )
        ],
    )
    pozycja_id = conn.execute("SELECT id FROM wyciag_pozycja").fetchone()[0]
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-25", pozycje=(("23", "1000.00", "230.00"),)
    )
    monkeypatch.setattr(bank_eksport, "eksportuj_wyciagi", _plik_zablokowany)

    wynik = uslugi_bank.zatwierdz_dopasowanie(
        cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst
    )

    assert any("bank eksportuj" in zdanie for zdanie in wynik.ostrzezenia)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == faktura_id


def test_zatwierdzenie_dopasowania_pisze_tylko_wyciag_roku_pozycji(cfg, conn, kontekst, monkeypatch):
    """Pozycje z 2024, 2025 i 2026; dopasowanie pozycji z 2026 zmienia tylko jej rok. Liczba wywołań zapisu
    wyciągu: jedno, z `rok=2026`. Przed poprawką `eksportuj_wyciagi` przepisywał wszystkie lata, czyli trzy wywołania."""
    from eliczydlo.bank import eksport as bank_eksport
    from eliczydlo.bank import model as bank_model
    from eliczydlo.uslugi import bank as uslugi_bank
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

    wywolania: list[int] = []

    def _licznik(conn, rok, sciezka):
        wywolania.append(rok)
        return sciezka

    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
    conn.commit()
    bank_model.importuj(
        conn,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty=data,
                kwota=Decimal("100.00"),
                opis=f"Wplata {data}",
                zrodlo_pliku="wyciag.csv",
                typ_zrodla="csv",
            )
            for data in ("2024-05-10", "2025-05-10", "2026-09-01")
        ],
    )
    pozycja_id = conn.execute("SELECT id FROM wyciag_pozycja WHERE data_waluty LIKE '2026-%'").fetchone()[0]
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-25", pozycje=(("23", "1000.00", "230.00"),)
    )
    monkeypatch.setattr(bank_eksport, "eksportuj_wyciagi", _licznik)

    uslugi_bank.zatwierdz_dopasowanie(cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst)

    assert wywolania == [2026]


def test_import_w_zewnetrznej_transakcji_nie_pisze_pliku_przed_commitem(cfg, conn, tmp_path, kontekst):
    """Eksport idzie po commicie. Gdy blok zewnętrzny się wycofa, nie może zostać po nim plik z niezatwierdzonymi wierszami."""
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.uslugi import bank as uslugi_bank

    zrodlo = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, zrodlo, kontekst=kontekst)
            raise RuntimeError("awaria po imporcie")

    assert not (tmp_path / "eksport" / "wyciagi-2026.csv").exists()
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 0


def test_importuj_mt940_i_eksportuj_tworzy_plik_wyciagow(cfg, conn, tmp_path, kontekst):
    from eliczydlo.uslugi import bank as uslugi_bank

    zrodlo = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"
    plik = tmp_path / "eksport" / "wyciagi-2026.csv"
    assert not plik.exists()

    wynik = uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, zrodlo, kontekst=kontekst)

    assert plik.is_file()
    assert plik in wynik.eksport
    assert len(wynik.zaimportowane) == wynik.liczba_pozycji

    # Import wyciągu NIE jest mutacją księgi — `kpir-2026.csv` nie
    # powstaje, bo `bank` nigdy nie pisze do KPIR.
    assert not (tmp_path / "eksport" / "kpir-2026.csv").exists()


def test_dopasuj_i_eksportuj_regeneruje_plik_wyciagow(cfg, conn, tmp_path, kontekst):
    """Faktura FV/2026/1 na 5000,00 zł brutto pasuje do wpłaty „Zaplata FV/2026/1 Gmina Testowa” (1.09.2026,
    +5000,00 zł). Automat przypina ją jako „pewne”, więc plik po dopasowaniu ma id faktury w wierszu tej
    wpłaty, a przed dopasowaniem ten wiersz jest pusty. Kwoty: 4065,04 zł netto + 934,96 zł VAT = 5000,00 zł."""
    from eliczydlo.uslugi import bank as uslugi_bank
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

    zrodlo = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"
    uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, zrodlo, kontekst=kontekst)
    # Automat nie dopasuje bez waluty rachunku z kartoteki (NULL to nie PLN).
    # Rachunek domyślny z fixture ma ten sam IBAN, co wyciąg.
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
    conn.commit()
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-25", pozycje=(("23", "4065.04", "934.96"),)
    )

    plik = tmp_path / "eksport" / "wyciagi-2026.csv"
    tresc_przed = plik.read_bytes()
    wynik = uslugi_bank.dopasuj_i_eksportuj(cfg, conn, kontekst=kontekst)
    tresc_po = plik.read_bytes()

    assert plik in wynik.eksport
    assert plik.is_file()
    assert tresc_po != tresc_przed
    przypiete = [w for w in csv.DictReader(tresc_po.decode("utf-8").splitlines()) if w["faktura_sprzedazy_id"]]
    assert len(przypiete) == 1
    assert przypiete[0]["faktura_sprzedazy_id"] == str(faktura_id)
    assert przypiete[0]["pewnosc_dopasowania"] == "pewne"


def test_zbadz_skladnik_i_eksportuj_zmienia_plik_eksportu(cfg, conn, tmp_path, kontekst):
    """Zbycie składnika dopisuje wiersz do księgi, więc podlega temu
    samemu inwariantowi co odpis: po mutacji księgi MUSI powstać eksport
    audytowy. Bez tego testu usunięcie eksportu z
    `uslugi.kpir.zbadz_skladnik_i_eksportuj` przechodziło całą suitę."""
    from eliczydlo.kpir import srodki_trwale

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek_id, "2026-08", kontekst=kontekst)

    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()

    wynik = uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        srodek_id,
        kontekst=kontekst,
        data_zbycia=date(2026, 8, 20),
        przyczyna="S",
        dokument="Umowa sprzedaży z 20.08.2026",
        przychod=Decimal("9000"),
    )

    tresc_po = plik.read_bytes()
    assert wynik.zbycie.kpir_wpis_id is not None
    assert tresc_po != tresc_przed
    assert plik in wynik.eksport


# --- księgi spółki: dziennik w dane/eksport po ręcznym dekrecie, zatwierdzeniu i storno ---

_POZYCJE_FV = [PozycjaDekretu("200", "Wn", Decimal("100.00")), PozycjaDekretu("700", "Ma", Decimal("100.00"))]


@pytest.fixture
def ksiegi_spolki(tmp_path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
        },
    )
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    ksiegi_plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=date(2027, 1, 1))
    ksiegi_model.otworz_okres(polaczenie, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    ksiegi_osoba.ustal(polaczenie, nazwa="Anna Testowa", od=date(2027, 1, 1))
    yield cfg, polaczenie
    polaczenie.close()


def _wiersze_dziennika(cfg) -> list[tuple[str, str, str, str]]:
    """(status, konto, strona, kwota) z pliku dziennika okresu 2027, bez nagłówków."""
    plik = cfg.sciezka("eksport") / "dziennik-2027-01-01_2027-12-31.csv"
    with plik.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.reader(f))
    return [(w[2], w[3], w[4], w[5]) for w in wiersze if len(w) == 8 and w[0].isdigit()]


def test_zaksieguj_dekret_spolki_zapisuje_dziennik_eksportu(ksiegi_spolki, kontekst):
    cfg, conn = ksiegi_spolki

    _, eksport = uslugi_ksiegi.zaksieguj_dekret_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="FV 1/2027",
        pozycje=_POZYCJE_FV,
    )

    assert _wiersze_dziennika(cfg) == [("zatwierdzony", "200", "Wn", "100.00"), ("zatwierdzony", "700", "Ma", "100.00")]
    assert cfg.sciezka("eksport") / "dziennik-2027-01-01_2027-12-31.csv" in eksport


def test_zatwierdz_dekret_roboczy_zapisuje_dziennik_eksportu(ksiegi_spolki, kontekst):
    cfg, conn = ksiegi_spolki
    dekret_id = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="FV 1/2027",
        pozycje=_POZYCJE_FV,
    )

    eksport = uslugi_ksiegi.zatwierdz_dekret(cfg, conn, kontekst=kontekst, dekret_id=dekret_id)

    assert _wiersze_dziennika(cfg) == [("zatwierdzony", "200", "Wn", "100.00"), ("zatwierdzony", "700", "Ma", "100.00")]
    assert cfg.sciezka("eksport") / "dziennik-2027-01-01_2027-12-31.csv" in eksport


def test_storno_dekretu_spolki_zapisuje_dziennik_eksportu(ksiegi_spolki, kontekst):
    """Storno zdejmuje kwoty po tych samych stronach: 100,00 Wn i 100,00 Ma daje -100,00 po obu stronach."""
    cfg, conn = ksiegi_spolki
    dekret_id, _ = uslugi_ksiegi.zaksieguj_dekret_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="FV 1/2027",
        pozycje=_POZYCJE_FV,
    )

    uslugi_ksiegi.stornuj_dekret_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 2),
        opis="Storno FV 1/2027",
    )

    assert _wiersze_dziennika(cfg) == [
        ("stornowany", "200", "Wn", "100.00"),
        ("stornowany", "700", "Ma", "100.00"),
        ("zatwierdzony", "200", "Wn", "-100.00"),
        ("zatwierdzony", "700", "Ma", "-100.00"),
    ]


def test_zapis_i_wycofanie_remanentu_miesiecznego_odswiezaja_remanenty_csv(cfg, conn, tmp_path, kontekst):
    """Uwaga N2. Ręcznie: remanent początkowy 0 zł, spis miesięczny 30 000 zł na koniec sierpnia (31.08). Po zapisie
    `remanenty.csv` ma wiersz `2026,miesieczny,2026-08-31,30000,`. Po wycofaniu tego wiersza już nie ma: plik nie zostaje
    z wycofaną kwotą."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "remanenty.csv"
    tresc_przed = plik.read_bytes()
    wiersz = b"2026,miesieczny,2026-08-31,30000,"

    uslugi_kpir.zapisz_remanent_miesieczny(cfg, conn, kontekst=kontekst, miesiac="2026-08", wartosc=Decimal("30000"))
    tresc_po_zapisie = plik.read_bytes()
    assert tresc_po_zapisie != tresc_przed
    assert wiersz in tresc_po_zapisie

    assert uslugi_kpir.wycofaj_remanent_miesieczny(cfg, conn, kontekst=kontekst, miesiac="2026-08") == Decimal("30000")
    tresc_po_wycofaniu = plik.read_bytes()
    assert wiersz not in tresc_po_wycofaniu
    assert tresc_po_wycofaniu == tresc_przed


def test_odmowa_eksportu_po_zapisie_remanentu_zostaje_w_bazie_i_jest_bazaerror(cfg, conn, tmp_path, kontekst, monkeypatch):
    """Remanent zapisuje się i zatwierdza przed eksportem. Gdy eksport odmówi (`ValueError`), `eksportuj_po_zmianie`
    zamienia to na `BazaError` z kodem `eksport.po_zapisie`: zapis zostaje w bazie, a strona nie zwalnia tokenu."""
    from eliczydlo.bledy import BazaError
    from eliczydlo.uslugi import eksport as uslugi_eksport

    def _brak_miejsca(cfg, conn, rok):
        raise ValueError("brak miejsca na dysku")

    monkeypatch.setattr(uslugi_eksport, "_eksportuj_pliki", _brak_miejsca)

    with pytest.raises(BazaError) as blad:
        uslugi_kpir.zapisz_remanent_i_eksportuj(
            cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
        )

    assert blad.value.kod == "eksport.po_zapisie"
    # Drugie połączenie widzi tylko zatwierdzony zapis, więc remanent naprawdę został w bazie.
    inne = db.polacz(tmp_path / "test.db")
    try:
        assert inne.execute("SELECT count(*) FROM remanent WHERE rok = 2026 AND typ = 'poczatkowy'").fetchone()[0] == 1
    finally:
        inne.close()


def test_odmowa_eksportu_po_dekrecie_zostawia_jeden_dekret_i_mowi_o_sprawdzeniu(tmp_path, capsys, monkeypatch):
    """Dekret zapisuje się przed eksportem. Gdy eksport odmówi (`PermissionError` z plików), polecenie kończy się
    kodem 1 i mówi, żeby sprawdzić, czy zapis już jest. W bazie zostaje dokładnie jeden dekret, bo nic nie zapisuje go drugi raz."""
    from eliczydlo.uslugi import eksport as uslugi_eksport

    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=timezone.utc))
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main([
        "--config", str(plik), "ksiegi", "okres", "otworz",
        "--nazwa", "2027", "--od", "2027-01-01", "--do", "2027-12-31",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01",
    ]) == 0
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej", "--od", "2027-01-01"]) == 0

    def _zablokowany_plik(*_args, **_kwargs):
        raise PermissionError("plik zablokowany")

    monkeypatch.setattr(uslugi_eksport, "_eksportuj_pliki", _zablokowany_plik)
    capsys.readouterr()

    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10", "--data-ksiegowania", "2027-03-10",
        "--opis", "Sprzedaż próbna",
        "--pozycja", "765:Wn:100,00",
        "--pozycja", "130:Ma:100,00",
    ]) == 1
    assert "sprawdź, czy jest już zapisana" in capsys.readouterr().out

    conn = db.polacz(tmp_path / "spolka" / "dane" / "eliczydlo.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    finally:
        conn.close()


def test_kopia_wyciagu_znika_gdy_zewnetrzna_transakcja_sie_wycofa(cfg, conn, tmp_path, kontekst):
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.uslugi import bank as uslugi_bank

    kopia = tmp_path / "wyciag.sta"
    kopia.write_bytes((REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta").read_bytes())

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, kopia, kontekst=kontekst, kopia=True)
            raise RuntimeError("awaria po imporcie")

    assert not kopia.exists()
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 0


def test_kopia_wyciagu_zostaje_po_udanym_imporcie(cfg, conn, tmp_path, kontekst):
    from eliczydlo.uslugi import bank as uslugi_bank

    kopia = tmp_path / "wyciag.sta"
    kopia.write_bytes((REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta").read_bytes())

    uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, kopia, kontekst=kontekst, kopia=True)

    assert kopia.exists()
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] > 0


def test_blad_eksportu_wyciagow_nie_blokuje_eksportu_roku_kpir(cfg, conn, monkeypatch):
    from eliczydlo.uslugi import bank as uslugi_bank
    from eliczydlo.uslugi import eksport as uslugi_eksport

    def wyciagi_zablokowane(_cfg, _conn, lata=None):
        raise OSError("plik wyciągów jest otwarty")

    wywolane: list[int] = []

    def po_zmianie(_cfg, _conn, rok):
        wywolane.append(rok)
        return [Path(f"kpir-{rok}.csv")]

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", wyciagi_zablokowane)
    monkeypatch.setattr(uslugi_eksport, "eksportuj_po_zmianie", po_zmianie)

    eksport, ostrzezenie = uslugi_bank.eksportuj_po_zapisie(cfg, conn, (2026, 2027))

    assert wywolane == [2026, 2027]
    assert [plik.name for plik in eksport] == ["kpir-2026.csv", "kpir-2027.csv"]
    assert ostrzezenie is not None and "wyciągów" in ostrzezenie


def test_blad_eksportu_jednego_roku_nie_blokuje_wyciagow_ani_innego_roku(cfg, conn, monkeypatch):
    from eliczydlo.uslugi import bank as uslugi_bank
    from eliczydlo.uslugi import eksport as uslugi_eksport

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", lambda _cfg, _conn, lata=None: [Path("wyciagi-2026.csv")])

    def po_zmianie(_cfg, _conn, rok):
        if rok == 2027:
            raise OSError("zablokowany plik KPiR 2027")
        return [Path(f"kpir-{rok}.csv")]

    monkeypatch.setattr(uslugi_eksport, "eksportuj_po_zmianie", po_zmianie)

    eksport, ostrzezenie = uslugi_bank.eksportuj_po_zapisie(cfg, conn, (2026, 2027))

    assert [plik.name for plik in eksport] == ["wyciagi-2026.csv", "kpir-2026.csv"]
    assert ostrzezenie is not None and "2027" in ostrzezenie


@pytest.fixture
def conn_bank(tmp_path):
    """Baza z rachunkiem własnym w PLN, na którym leży wpłata z wyciągu."""
    from tests.test_bank_dopasowanie import _rachunek_wlasny

    polaczenie = db.polacz(tmp_path / "bank.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _wplata_na_fakture_sprzedazy(conn) -> tuple[int, int]:
    """Faktura sprzedaży brutto 1230,00 zł (1000,00 + 230,00 VAT) i wpłata 1230,00 zł z tą samą kwotą."""
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje

    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja = _dodaj_pozycje(conn, data_waluty="2026-09-05", kwota=Decimal("1230.00"), opis="wplata")
    return faktura, pozycja


def test_rozstrzygniecie_bez_eksportu_nie_rusza_plikow_wyciagow(conn_bank, cfg, monkeypatch):
    from eliczydlo.uslugi import bank as uslugi_bank

    wywolania: list[str] = []

    def wyciagi_zablokowane(_cfg, _conn):
        wywolania.append("wyciagi")
        raise PermissionError("plik wyciągów jest otwarty")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", wyciagi_zablokowane)
    faktura, pozycja = _wplata_na_fakture_sprzedazy(conn_bank)

    uslugi_bank.rozstrzygnij_bez_eksportu(
        cfg, conn_bank, pozycja, faktura_id=faktura, typ="sprzedaz", kontekst=kontekst_testowy()
    )

    assert conn_bank.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] == faktura
    assert wywolania == []


def test_zatwierdzenie_z_zablokowanym_wyciagiem_zostawia_zapis_i_jedno_ostrzezenie(conn_bank, cfg, monkeypatch):
    from eliczydlo.uslugi import bank as uslugi_bank

    def wyciagi_zablokowane(_cfg, _conn):
        raise PermissionError("plik wyciągów jest otwarty")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", wyciagi_zablokowane)
    faktura, pozycja = _wplata_na_fakture_sprzedazy(conn_bank)

    wynik = uslugi_bank.zatwierdz_dopasowanie(
        cfg, conn_bank, pozycja, faktura_id=faktura, typ="sprzedaz", kontekst=kontekst_testowy()
    )

    assert conn_bank.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] == faktura
    assert len([z for z in wynik.ostrzezenia if "bank eksportuj" in z]) == 1


# --- księgi spółki: bilans otwarcia i odpis amortyzacji idą do dane/eksport jak pozostałe zapisy ---


def _zestawienie_spolki(cfg) -> list[list[str]]:
    """Wiersze zestawienia obrotów i sald okresu 2027 z `dane/eksport`, łącznie z nagłówkiem."""
    (plik,) = cfg.sciezka("eksport").glob("obroty-salda-*.csv")
    with plik.open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_bilans_otwarcia_spolki_zapisuje_zestawienie_eksportu(ksiegi_spolki, kontekst):
    """Ręcznie: bilans otwarcia 130 Wn 5000,00 i 800 Ma 5000,00, więc bilans otwarcia konta 130 w zestawieniu to
    5000,00 po stronie Wn, a konta 800 to 5000,00 po stronie Ma. Zanim bilans trafił do eksportu, plik nie istniał."""
    cfg, conn = ksiegi_spolki
    okres = ksiegi_model.okres_dla_daty(conn, date(2027, 1, 1))

    polecenia.wprowadz_bilans_otwarcia(
        cfg,
        conn,
        kontekst=kontekst,
        okres_id_tekst=str(okres.id),
        pozycje=[
            {"konto": "130", "strona": "Wn", "kwota": "5000,00"},
            {"konto": "800", "strona": "Ma", "kwota": "5000,00"},
        ],
    )

    wiersze = {w[0]: w for w in _zestawienie_spolki(cfg) if w and w[0] in ("130", "800")}
    assert wiersze["130"][2] == "5000.00"
    assert wiersze["800"][3] == "5000.00"


def test_odpis_spolki_zapisuje_dekret_w_dzienniku_eksportu(ksiegi_spolki, kontekst):
    """Ręcznie: środek 60 000,00 przy stawce bilansowej 20 % rocznie to 60 000,00 × 20 % / 12 = 1 000,00 zł
    miesięcznie. Dekret Wn 400 / Ma 070 o tej kwocie ma stać w dzienniku okresu w `dane/eksport`."""
    cfg, conn = ksiegi_spolki
    srodek_id = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika, metoda_amortyzacji
        ) VALUES ('Samochód dostawczy', '491', '2027-01-15', '60000.00', '0.20', 'srodek_trwaly', 'liniowa')
        """
    ).lastrowid
    conn.commit()
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_id, stawka=Decimal("0.20")
    )

    polecenia.zaksieguj_odpis(cfg, conn, srodek_id, "2027-02", kontekst=kontekst)

    wiersze = _wiersze_dziennika(cfg)
    assert ("zatwierdzony", "400", "Wn", "1000.00") in wiersze
    assert ("zatwierdzony", "070", "Ma", "1000.00") in wiersze


def test_zaksiegowanie_w_cudzej_transakcji_nie_zostawia_wpisu_w_pliku(cfg, conn, tmp_path, kontekst):
    """Zewnętrzna transakcja księguje przychód i się wycofuje. Eksport idzie dopiero po commicie, więc plik KPiR zostaje
    taki sam jak przed i nie niesie wpisu, którego nie ma w bazie. Przed poprawką plik powstawał w środku transakcji
    i po wycofaniu zawierał cofnięty wpis: asercja na bajty pliku pada."""
    from eliczydlo.core.transakcja import transakcja

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()
    wpisy_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]

    with pytest.raises(RuntimeError, match="awaria po księgowaniu"):
        with transakcja(conn):
            uslugi_kpir.zaksieguj_przychod_i_eksportuj(
                cfg,
                conn,
                rok=2026,
                miesiac="2026-08",
                data_zdarzenia=date(2026, 8, 20),
                nip_kontrahenta="1111111111",
                nazwa_kontrahenta="Gmina Testowa",
                opis="Test przychodu",
                kwota_netto=Decimal("1000.00"),
                nip_pracodawcow=[],
                nr_dowodu="FV 1/TEST",
                kontekst=kontekst,
            )
            raise RuntimeError("awaria po księgowaniu")

    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == wpisy_przed
    assert plik.read_bytes() == tresc_przed


def test_blad_zapisu_rejestru_po_zaksiegowaniu_zostaje_w_bazie_i_idzie_jako_bazaerror(
    cfg, conn, tmp_path, kontekst, monkeypatch
):
    """Zapis rejestru VAT rzuca PermissionError po zatwierdzeniu księgowania. Wpis zostaje w bazie, wołający dostaje
    `BazaError` z kodem `eksport.po_zapisie`, a stary plik rejestru zostaje nietknięty. Przed poprawką eksport szedł
    w środku transakcji: ten sam błąd cofał wpis, więc liczba wpisów nie rosła i wyjątek nie mówił, że zapis się udał."""
    from eliczydlo.bledy import BazaError
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    rejestr = tmp_path / "eksport" / "rejestr-vat-sprzedaz-2026.csv"
    rejestr.write_bytes(b"stary rejestr\n")
    wpisy_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]

    def _zablokowany(*_args, **_kwargs):
        raise PermissionError("plik rejestru otwarty w arkuszu")

    monkeypatch.setattr(rv_eksport, "eksportuj_wszystko", _zablokowany)
    with pytest.raises(BazaError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 20),
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Test przychodu",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
            nr_dowodu="FV 1/TEST",
            kontekst=kontekst,
        )

    assert blad.value.kod == "eksport.po_zapisie"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == wpisy_przed + 1
    assert rejestr.read_bytes() == b"stary rejestr\n"


def test_zakup_z_grudnia_otrzymany_w_styczniu_odswieza_rejestr_roku_otrzymania(cfg, conn, tmp_path, kontekst):
    """Faktura z 28.12.2026 otrzymana 05.01.2027 księgowana w miesiącu kosztu 2026-12 trafia do rejestru VAT 2027-01.
    Plik `rejestr-vat-zakup-2027.csv` ma zawierać jej wiersz, więc eksport odświeża też rok otrzymania. Przed poprawką
    eksport szedł tylko za rok miesiąca kosztu, a plik 2027 zostawał ze starą treścią: asercja na numer faktury pada."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    _wstaw_fakture_zakupu(conn)
    # Okres zakupu z KSeF to późniejszy z miesiąca nadania numeru (dzień wpływu) i miesiąca wykonania
    # (art. 86 ust. 10 i 10b pkt 1 ustawy o VAT). Wykonanie to dzień wystawienia, bo XML bez P_6, więc tu
    # wpływ wyznacza nadanie numeru KSeF w styczniu.
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = '2026-12-28', data_przyjecia_ksef = '2027-01-05T10:00:00+00:00', "
        "data_nadania_numeru = '2027-01-05T10:00:00+00:00' WHERE id = 1"
    )
    conn.commit()
    plik_2027 = tmp_path / "eksport" / "rejestr-vat-zakup-2027.csv"
    plik_2027.write_bytes(b"stary rejestr\n")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, 1, miesiac="2026-12", kolumna_kosztu="15", kontekst=kontekst
    )

    assert wynik.rejestr_vat_id is not None
    assert conn.execute("SELECT okres FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)).fetchone()[0] == "2027-01"
    assert plik_2027 in wynik.eksport
    assert b"FV/ZAKUP/1" in plik_2027.read_bytes()
