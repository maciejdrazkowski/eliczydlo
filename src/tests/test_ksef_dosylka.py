"""Testy `ksef.dosylka` — bez dosyłki tryb offline24 jest ślepą uliczką
.
Dowód: faktura wystawiona w trybie offline (XML już na dysku, status
'offline' w bazie) zostaje odnaleziona i wysłana, dostaje numer KSeF,
status w bazie się zmienia, UPO trafia na dysk — bez ponownego budowania
XML (dosyłka wysyła DOKŁADNIE ten sam plik)."""

from __future__ import annotations

import base64
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import re

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import KsefError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import ponawianie
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import przeniesienie
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

_SESSREF = "DOSYLKA-SESJA-1"
_UPOREF = "DOSYLKA-UPO-1"
_KSEF_NUMBER = "DOSYLKA-KSEF-0001"
_BL_REQUEST_ID = "DOSYLKA-BL-REQUEST-1"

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
            # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną
            # wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            "sciezki": {"biezace": "biezace"},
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
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )

def test_dosylka_bez_faktur_offline_zwraca_pusta_liste(conn, cfg):
    assert ksef_dosylka.dosylka(cfg, conn, srodowisko="test") == []

def test_dosylka_bez_faktur_offline_nie_uwierzytelnia(conn, cfg, monkeypatch):
    """: inwariant, na którym stoi kolejność w `WynikDosylkiFaktury.
    ostrzezenia_bezpieczenstwa` (pierwszy element listy niesie ostrzeżenie
    CAŁEJ partii — patrz komentarz przy tym polu) — gwarancja "pierwszy
    element jest obecny, gdy uwierzytelnienie w ogóle zaszło" trzyma się
    WYŁĄCZNIE tego, że `dosylka` wraca pustą listą PRZED wywołaniem
    `uwierzytelnij`, kiedy nie ma nic do wysłania, nigdy po nim. Nic poza
    kolejnością dwóch linii w `dosylka` tego nie pilnuje — komentarz nie
    jest strażnikiem.

    `test_dosylka_bez_faktur_offline_zwraca_pusta_liste` dowodzi tylko
    wyniku (`== []`), który zostałby taki sam nawet gdyby ta kolejność się
    odwróciła. Ten test dowodzi wprost samej przyczyny, od strony
    odbiorcy, bez zaglądania do wnętrza `dosylka`: przy braku faktur
    offline `uwierzytelnij` w ogóle nie zostaje wywołane."""

    def _nie_wolno_uwierzytelniac(*args, **kwargs):
        raise AssertionError(
            "uwierzytelnij() wywołane mimo braku faktur offline do wysłania — "
            "inwariant „pierwszy element listy niesie ostrzeżenie” jest złamany."
        )

    monkeypatch.setattr(ksef_dosylka.ksef_auth, "uwierzytelnij", _nie_wolno_uwierzytelniac)

    assert ksef_dosylka.dosylka(cfg, conn, srodowisko="test") == []

def test_dosylka_wysyla_fakture_offline_i_aktualizuje_status(conn, cfg, monkeypatch):
    # Wystawienie w trybie offline nie dotyka KSeF — ale `bialalista.sprawdz`
    # jest krokiem 3 orkiestracji NIEZALEŻNIE od trybu (patrz docstring
    # modułu `faktury/wystaw.py`), więc wciąż trzeba podstawić `http`,
    # inaczej biała lista łączy się naprawdę i łapie blokadę sieci z testów.
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )
    assert wynik.status == "offline"
    assert wynik.nr_ksef is None
    xml_przed_dosylka = wynik.sciezka_xml.read_bytes()

    # Atrapa zapamiętuje bajty, które dosyłka faktycznie oddaje do wysyłki, i przekazuje
    # wywołanie do prawdziwej `wyslij_fakture`, więc przepływ HTTP zostaje ten sam.
    wyslane: list[bytes] = []
    prawdziwa_wysylka = ksef_dosylka.ksef_wyslij.wyslij_fakture

    def _zapamietaj_wysylke(base_url, sesja, xml, client=None, conn=None, *, przed_wyslaniem):
        wyslane.append(xml)
        return prawdziwa_wysylka(base_url, sesja, xml, client=client, conn=conn, przed_wyslaniem=przed_wyslaniem)

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", _zapamietaj_wysylke)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyniki) == 1
    assert wyniki[0].faktura_id == wynik.faktura_id
    assert wyniki[0].nr_ksef == _KSEF_NUMBER
    assert wyniki[0].status == "przyjeta"

    # XML wysłany w dosyłce to DOKŁADNIE ten sam plik co przy wystawieniu
    # — dosyłka nie buduje faktury od nowa.
    assert wynik.sciezka_xml.read_bytes() == xml_przed_dosylka
    # Dowód od strony KSeF: do wysyłki poszły DOKŁADNIE te bajty, które dostał nabywca.
    # Sam porównanie pliku na dysku nie łapie przebudowy XML w pamięci przed wysyłką.
    assert wyslane == [xml_przed_dosylka]

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)).fetchone()
    assert wiersz["status"] == "przyjeta"
    assert wiersz["nr_ksef"] == _KSEF_NUMBER
    assert wiersz["sciezka_upo"] is not None
    from pathlib import Path

    assert Path(wiersz["sciezka_upo"]).is_file()

def test_termin_dosylki_offline24_daje_nastepny_dzien_roboczy():
    """art. 106nda ust. 2 ustawy o VAT: dosyłka „niepóźniej niż
    w NASTĘPNYM dniu roboczym po dniu wystawienia". Czwartek → piątek,
    piątek → poniedziałek (sobota i niedziela nie są dniami roboczymi),
    a piątek przed Wielkanocą → wtorek, bo poniedziałek wielkanocny jest
    dniem ustawowo wolnym."""
    assert ksef_dosylka.termin_dosylki_offline24(date(2026, 8, 27)) == date(2026, 8, 28)
    assert ksef_dosylka.termin_dosylki_offline24(date(2026, 8, 28)) == date(2026, 8, 31)
    assert ksef_dosylka.termin_dosylki_offline24(date(2026, 4, 3)) == date(2026, 4, 7)

def test_dzien_roboczy_numer_awaria_siodmy_dzien_omija_przeszkody():
    """art. 106nf ust. 4 ustawy o VAT: dosyłka w terminie 7 dni roboczych
    od dnia zakończenia awarii; dzień zakończenia nie wchodzi do biegu
    (art. 12 § 1 Ordynacji podatkowej, t.j. Dz.U. 2026 poz. 622).
    Zakończenie w środę 28.04.2027: 29-30.04 to dni 1-2, 1.05 (sobota),
    2.05 (niedziela) i 3.05 (święto Konstytucji 3 Maja) nie liczą się,
    4-7.05 to dni 3-6, 8-9.05 weekend, więc siódmy dzień roboczy to
    poniedziałek 10.05.2027 — naiwne „+7 dni kalendarzowych
    i przesunięcie" dałoby 5.05.2027."""
    assert ksef_dosylka.dzien_roboczy_numer(date(2027, 4, 28), 7) == date(2027, 5, 10)
    assert ksef_dosylka.termin_dosylki_awarii(date(2027, 4, 28)) == date(2027, 5, 10)

def test_termin_dosylki_niedostepnosci_nastepny_dzien_roboczy():
    """art. 106nh ust. 2 ustawy o VAT: dosyłka niepóźniej niż w
    następnym dniu roboczym po zakończeniu niedostępności — zakończenie
    6.08.2026 (czwartek) daje piątek 7.08.2026, zakończenie w piątek
    7.08.2026 daje poniedziałek 10.08.2026 (weekend nie liczy się)."""
    assert ksef_dosylka.termin_dosylki_niedostepnosci(date(2026, 8, 6)) == date(2026, 8, 7)
    assert ksef_dosylka.termin_dosylki_niedostepnosci(date(2026, 8, 7)) == date(2026, 8, 10)

def test_dosylka_pomina_fakture_z_przypadku_komunikat(conn, cfg, monkeypatch):
    """Przypadek 'komunikat' (awaria ogłoszona w środkach społecznego
    przekazu, bo Biuletyn Informacji Publicznej był niedostępny,
    art. 106ne ust. 3 ustawy o VAT) oznacza brak dosyłki w ogóle
    (art. 106ng w zw. z art. 106nf ust. 7 i art. 106nha pkt 2): faktura
    nie wraca na listę dosyłki, nie dostaje numeru KSeF i to jest jej
    stan KOŃCOWY, nie zaległość."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            offline_przypadek="komunikat",
            http=klient_wystawienia,
        )
    assert wynik.status == "offline"

    def _nie_wolno_uwierzytelniac(*args, **kwargs):
        raise AssertionError(
            "dosyłka uwierzytelniła się, choć jedyną fakturą offline "
            "był przypadek 'komunikat', który dosyłki nie ma wcale."
        )

    monkeypatch.setattr(
        ksef_dosylka.ksef_auth, "uwierzytelnij", _nie_wolno_uwierzytelniac
    )
    assert ksef_dosylka.dosylka(cfg, conn, srodowisko="test") == []

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT status, nr_ksef, offline_przypadek FROM faktura_sprzedazy "
        "WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert wiersz["status"] == "offline"
    assert wiersz["nr_ksef"] is None
    assert wiersz["offline_przypadek"] == "komunikat"

@pytest.mark.parametrize("przypadek", ["awaria", "niedostepnosc"])
def test_dosylka_za_fakture_z_deklarowana_awaria_wchodzi_na_liste(conn, cfg, przypadek):
    """Przypadki 'awaria' i 'niedostepnosc' MAJĄ dosyłkę (art. 106nf
    ust. 4, art. 106nh ust. 2 ustawy o VAT), więc idą na listę dosyłki
    tak samo jak offline24 — wyłączenie dotyczy wyłącznie 'komunikat'.
    Każdy przypadek ma własną parametryzację, bo filtr listy czyta `offline_przypadek`
    i pomyłka w warunku dotyka tylko jednego z nich."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            offline_przypadek=przypadek,
            http=klient_wystawienia,
        )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert [pozycja.faktura_id for pozycja in wyniki] == [wynik.faktura_id]
    assert wyniki[0].nr_ksef == _KSEF_NUMBER
    assert wyniki[0].status == "przyjeta"

def _wygeneruj_p12(haslo: bytes | None) -> bytes:
    """Duplikat `test_core_sekrety.py::_wygeneruj_p12`/`test_ksef_auth.py
    ::_wygeneruj_p12` — trzeci plik, trzecia warstwa (`ksef.dosylka`),
    własna mała kopia zamiast importu między plikami testów."""
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test")])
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
    return pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=klucz,
        cert=cert,
        cas=None,
        encryption_algorithm=(
            serialization.BestAvailableEncryption(haslo) if haslo else serialization.NoEncryption()
        ),
    )

def test_dosylka_niesie_ostrzezenie_bezpieczenstwa_na_pierwszej_pozycji(conn, tmp_path):
    """: `uwierzytelnij` w `dosylka` biegnie RAZ, przed pętlą po
    fakturach offline — ostrzeżenie o haśle `.p12` jawnym tekstem musi
    więc dotrzeć do wołającego przez WYNIK, nie `print` (bliźniak
    ). Dowód od strony odbiorcy: prawdziwy `ksef-test.p12` zaszyfrowany
    hasłem jawnym w `secrets.toml`, tak jak właściciel naprawdę by go
    zostawił — nie zmockowana sesja."""
    sekrety_dir = tmp_path / "sekrety"
    podmiot = sekrety_dir / "1122003017"
    podmiot.mkdir(parents=True)
    (podmiot / "ksef-test.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (podmiot / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_test = "tajne-haslo"\n', encoding="utf-8"
    )
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(sekrety_dir)},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyniki) == 1
    ostrzezenia = wyniki[0].ostrzezenia_bezpieczenstwa
    assert len(ostrzezenia) == 1
    assert "jawnym tekstem" in ostrzezenia[0]
    assert "tajne-haslo" not in ostrzezenia[0]

def test_dosylka_bez_wczesniejszego_numeru_dziala_jak_dotad(conn, cfg):
    # Kontrola pozytywna dla testu poniżej: faktura BEZ zapisanego numeru
    # KSeF przechodzi dosyłkę normalnie i dostaje numer z odpowiedzi KSeF.
    # Bez tego testu test_dosylka_z_juz_nadanym_numerem_odmawia przechodziłby
    # też dla funkcji, która odmawia BEZWARUNKOWO — czyli niczego by nie
    # dowodził o straży, tylko o istnieniu jakiegokolwiek wyjątku.
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )
    assert wynik.nr_ksef is None

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyniki) == 1
    assert wyniki[0].nr_ksef == _KSEF_NUMBER

def test_dosylka_z_juz_nadanym_numerem_odmawia_i_nie_nadpisuje(conn, cfg, monkeypatch):
    # Zmierzony błąd: faktura ze statusem 'offline', która JUŻ ma zapisany
    # numer KSeF (np. z wcześniejszej wysyłki do innego środowiska, po
    # której status w bazie nie został zaktualizowany) — dosyłka NIE może
    # po cichu nadpisać go nowym numerem. Numer KSeF jest identyfikatorem
    # dokumentu w rejestrze państwowym, jego cicha podmiana to utrata
    # dowodu, nie kosmetyka.
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )
    assert wynik.nr_ksef is None
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        zdrowa = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )
    assert zdrowa.nr_ksef is None

    # Odmowa ma zapać przed uwierzytelnieniem i przed pierwszą wysyłką całej partii:
    # każde wywołanie atrapy przerywa test, zanim odmowa zostanie sprawdzona.
    def _nie_wolno(*args, **kwargs):
        raise AssertionError("odmowa partii przyszła za późno: dosyłka już uwierzytelnia albo wysyła")

    monkeypatch.setattr(ksef_dosylka.ksef_auth, "uwierzytelnij", _nie_wolno)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_nie_wolno))

    stary_numer = "TEST-KSEF-STARY-0001"
    conn.execute(
        "UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE id = ?",
        (stary_numer, wynik.faktura_id),
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(ksef_dosylka.KsefError, match=stary_numer):
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT nr_ksef, status FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()
    assert wiersz["nr_ksef"] == stary_numer
    assert wiersz["status"] == "offline"

    # Zdrowa faktura tej samej partii też nie idzie do KSeF: nie ma próby, nie ma numeru.
    wiersz_zdrowej = conn.execute(
        "SELECT nr_ksef, status FROM faktura_sprzedazy WHERE id = ?", (zdrowa.faktura_id,)
    ).fetchone()
    assert wiersz_zdrowej["nr_ksef"] is None
    assert wiersz_zdrowej["status"] == "offline"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0

class _WynikOdrzuconyDosylka:
    """Stub `WynikWysylki` — trzeci koniec wysyłki (patrz `WynikWysylki
    .odrzucona` w ksef/wyslij.py), duplikat `_WynikOdrzucony` z
    `test_faktury_odrzucenie.py` (jest tam nie tu — dosyłka monkeypatchuje
    `ksef_dosylka.ksef_wyslij.wyslij_fakture`, faktury.wystaw monkeypatchuje
    `faktury_wystaw.ksef_wyslij.wyslij_fakture`, dwa różne moduły)."""

    session_ref = "DOSYLKA-SESJA-ODRZUCONA"
    nr_ksef = None
    upo_ref = None
    upo_xml = None
    status_kod = 415
    status_opis = "Niepoprawna struktura dokumentu"
    przyjeta = False
    odrzucona = True
    powod_odrzucenia = "KSeF 415 — Niepoprawna struktura dokumentu — pole P_15"

class _WynikPrzyjetyDosylka:
    session_ref = "DOSYLKA-SESJA-PRZYJETA"
    nr_ksef = "DOSYLKA-KSEF-PO-ODRZUCENIU"
    upo_ref = None
    upo_xml = None
    status_kod = 200
    status_opis = "ok"
    przyjeta = True
    odrzucona = False
    powod_odrzucenia = None

def test_dosylka_odrzucenie_jednej_faktury_nie_przerywa_partii(conn, cfg, monkeypatch):
    """: `dosylka.py` czytał tylko `wynik_wysylki.przyjeta` — pole
    `odrzucona`/`powod_odrzucenia` (`WynikWysylki`, trzeci koniec wysyłki,
    osobny od „przyjęto" i „nie wiadomo") nie było czytane WCALE, więc
    odrzucona w dosyłce faktura lądowała jako status='wyslana',
    nr_ksef=NULL — nie do odróżnienia od faktury, która wciąż czeka.

    Dowód: partia dwóch faktur offline, pierwsza odrzucona przez KSeF,
    druga przyjęta. Pierwsza dostaje status='odrzucona' i zapisany powód
    (ten sam wzorzec co `faktury/wystaw.py`), DRUGA MIMO TO zostaje
    wysłana i przyjęta — jedna odmowa nie przerywa cicho reszty partii
   ."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        pierwsza = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
        druga = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    assert pierwsza.status == "offline"
    assert druga.status == "offline"

    kolejka = [_WynikOdrzuconyDosylka(), _WynikPrzyjetyDosylka()]

    def _wyslij_z_kolejki(base_url, sesja, xml, client=None, conn=None):
        return kolejka.pop(0)

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij_z_kolejki))

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyniki) == 2, "obie faktury partii muszą dojść do wyniku — żadna nie może zniknąć po cichu"

    odrzucona, przyjeta = wyniki
    assert odrzucona.faktura_id == pierwsza.faktura_id
    assert odrzucona.status == "odrzucona"
    assert odrzucona.nr_ksef is None
    assert odrzucona.powod_odrzucenia == _WynikOdrzuconyDosylka.powod_odrzucenia

    assert przyjeta.faktura_id == druga.faktura_id
    assert przyjeta.status == "przyjeta"
    assert przyjeta.nr_ksef == _WynikPrzyjetyDosylka.nr_ksef
    assert przyjeta.powod_odrzucenia is None

    conn.row_factory = sqlite3.Row
    wiersz_odrzucona = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE id = ?", (pierwsza.faktura_id,)
    ).fetchone()
    assert wiersz_odrzucona["status"] == "odrzucona"
    assert wiersz_odrzucona["nr_ksef"] is None
    assert "P_15" in wiersz_odrzucona["powod_odrzucenia"]

    wiersz_przyjeta = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE id = ?", (druga.faktura_id,)
    ).fetchone()
    assert wiersz_przyjeta["status"] == "przyjeta"
    assert wiersz_przyjeta["nr_ksef"] == _WynikPrzyjetyDosylka.nr_ksef

    proba_odrzucona = conn.execute(
        "SELECT * FROM proba_wysylki_ksef WHERE faktura_id = ?", (pierwsza.faktura_id,)
    ).fetchone()
    assert proba_odrzucona["zakonczono_ts"] is not None
    assert proba_odrzucona["wynik"] == "odrzucona"

    wpis_dziennika = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'faktura_odrzucona_ksef'"
    ).fetchone()
    assert wpis_dziennika is not None, "odrzucenie w dosyłce musi mieć ten sam typ wpisu dziennika co online"

def test_dosylka_oddaje_wynik_przyjetej_przed_bledem_kolejnej(conn, cfg, monkeypatch):
    """Partia dwóch faktur offline: pierwsza przyjęta przez KSeF, przy drugiej wyjątek z warstwy HTTP.

    Dosyłka przerywa się (stan drugiej jest nieznany), ale wynik pierwszej musi trafić do `po_fakturze`
    zanim wyjątek wyjdzie na zewnątrz. Inaczej kolumna 3 KPiR, eksport i PDF tej faktury nie powstają,
    a ponowna dosyłka jej już nie obejmie.

    MUTACJA-DOWOD: bez wywołania `po_fakturze` po pierwszej fakturze lista `widziane` zostaje pusta."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        pierwsza = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
        faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )

    kolejka: list[object] = [_WynikPrzyjetyDosylka(), httpx.ReadTimeout("brak odpowiedzi")]

    def _wyslij_z_kolejki(base_url, sesja, xml, client=None, conn=None):
        wynik = kolejka.pop(0)
        if isinstance(wynik, Exception):
            raise wynik
        return wynik

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij_z_kolejki))

    widziane: list[ksef_dosylka.WynikDosylkiFaktury] = []
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(httpx.ReadTimeout):
            ksef_dosylka.dosylka(
                cfg, conn, srodowisko="test", http=client, po_fakturze=widziane.append
            )

    assert [w.faktura_id for w in widziane] == [pierwsza.faktura_id]
    assert widziane[0].status == "przyjeta"
    assert widziane[0].nr_ksef == _WynikPrzyjetyDosylka.nr_ksef


def test_dosylka_faktura_odrzucona_jest_osiagalna_dla_zastepczej(conn, cfg, monkeypatch):
    """Warunek `faktury/wystaw.py:174` (`_sprawdz_zastepowana`) przepuszcza
    tylko fakturę ze statusem 'odrzucona'. Zanim to zostało naprawione,
    dosyłka zapisywała status='wyslana' dla faktury odrzuconej przez
    KSeF — `--zastepuje-fakture-id` odmawiałby jej zastąpienia."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        odrzucana = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )

    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture",
        atrapa_wysylki(lambda base_url, sesja, xml, client=None, conn=None: _WynikOdrzuconyDosylka()),
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert wyniki[0].status == "odrzucona"

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_zastepczej:
        zastepcza = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline",
            zastepuje_fakture_id=odrzucana.faktura_id, http=klient_zastepczej,
        )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (zastepcza.faktura_id,)
    ).fetchone()
    assert wiersz["zastepuje_fakture_id"] == odrzucana.faktura_id

def test_dosylka_nie_wysyla_offline_do_innego_srodowiska(conn, cfg):
    """Faktura wystawiona offline na produkcji nie może pójść do środowiska domyślnego (test).
    Dosyłka pomija taką fakturę z powodem, przed uwierzytelnieniem i bez jednego żądania do KSeF,
    a faktura zostaje offline."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", srodowisko="prod", http=klient_wystawienia,
        )

    def bez_zadan(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"dosyłka nie może wysyłać żądań: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(bez_zadan)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, http=client)

    assert [w.status for w in wyniki] == ["pominieta"]
    assert "'prod'" in (wyniki[0].powod_pominiecia or "")
    status = conn.execute("SELECT status FROM faktura_sprzedazy").fetchone()[0]
    assert status == "offline"

def _offline_wynik(conn, cfg):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        return faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_wystawienia,
        )


def _zlicz_wysylki_faktur(wysylki: list[str]) -> httpx.MockTransport:
    """Mock KSeF, który zapisuje ścieżkę każdego POST-a faktury (`/sessions/online/{ref}/invoices`)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/invoices"):
            wysylki.append(request.url.path)
        return _mock_handler(request)

    return httpx.MockTransport(handler)


def test_dosylka_brak_pliku_xml_pomija_fakture_z_powodem_i_wysyla_reszte(conn, cfg):
    """Faktura, której plik XML zniknął z dysku, nie zatrzymuje partii: dostaje status 'pominieta' z numerem,
    ścieżką i powodem, a następna faktura idzie do KSeF."""
    brakujaca = _offline_wynik(conn, cfg)
    druga = _offline_wynik(conn, cfg)
    brakujaca.sciezka_xml.unlink()

    wysylki: list[str] = []
    with httpx.Client(transport=_zlicz_wysylki_faktur(wysylki)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wysylki) == 1
    po_id = {w.faktura_id: w for w in wyniki}
    assert po_id[brakujaca.faktura_id].status == "pominieta"
    powod = po_id[brakujaca.faktura_id].powod_pominiecia
    assert brakujaca.numer in powod
    assert str(brakujaca.sciezka_xml) in powod
    assert po_id[druga.faktura_id].status == "przyjeta"


def _zmien_jedna_cyfre_kwoty(bajty: bytes) -> bytes:
    """Pierwsza kwota w XML z jedną zmienioną cyfrą po zapisie; reszta bajtów bez zmian."""
    dopasowanie = re.search(rb">(\d+)\.\d{2}<", bajty)
    assert dopasowanie is not None, "w XML nie ma kwoty do zmiany"
    calkowita = dopasowanie.group(1)
    nowa_cyfra = b"1" if calkowita[:1] != b"1" else b"2"
    return bajty[: dopasowanie.start(1)] + nowa_cyfra + calkowita[1:] + bajty[dopasowanie.end(1):]


def test_dosylka_zmieniony_xml_nie_wychodzi_a_nastepna_faktura_tak(conn, cfg):
    """Jedna cyfra kwoty zmieniona w pliku po zapisie: jego treść nie zgadza się z dziennikiem, więc nie wychodzi
    do KSeF. Druga faktura z partii wychodzi."""
    zmieniona = _offline_wynik(conn, cfg)
    druga = _offline_wynik(conn, cfg)
    bajty = zmieniona.sciezka_xml.read_bytes()
    zmieniona.sciezka_xml.write_bytes(_zmien_jedna_cyfre_kwoty(bajty))

    wysylki: list[str] = []
    with httpx.Client(transport=_zlicz_wysylki_faktur(wysylki)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wysylki) == 1
    po_id = {w.faktura_id: w for w in wyniki}
    assert po_id[zmieniona.faktura_id].status == "pominieta"
    assert zmieniona.numer in po_id[zmieniona.faktura_id].powod_pominiecia
    assert po_id[druga.faktura_id].status == "przyjeta"


def test_dosylka_faktura_przyjeta_przez_inny_proces_nie_wychodzi_drugi_raz(conn, cfg, monkeypatch):
    """Inny proces przyjął pierwszą fakturę między odczytem partii a wysyłką. Status czytany w transakcji z próbą
    to pokazuje: zero POST-a i zero nowych prób dla tej faktury, a reszta partii idzie dalej."""
    pierwsza = _offline_wynik(conn, cfg)
    druga = _offline_wynik(conn, cfg)
    prawdziwe_uwierzytelnienie = ksef_dosylka.ksef_auth.uwierzytelnij

    def uwierzytelnij_po_zmianie_stanu(*args, **kwargs):
        conn.execute(
            "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = ? WHERE id = ?",
            ("INNY-PROCES-1", pierwsza.faktura_id),
        )
        conn.commit()
        return prawdziwe_uwierzytelnienie(*args, **kwargs)

    monkeypatch.setattr(ksef_dosylka.ksef_auth, "uwierzytelnij", uwierzytelnij_po_zmianie_stanu)

    wysylki: list[str] = []
    with httpx.Client(transport=_zlicz_wysylki_faktur(wysylki)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wysylki) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ?", (pierwsza.faktura_id,)
    ).fetchone()[0] == 0
    po_id = {w.faktura_id: w for w in wyniki}
    assert po_id[pierwsza.faktura_id].status == "pominieta"
    assert "obsłużona przez inny proces" in po_id[pierwsza.faktura_id].powod_pominiecia
    assert po_id[druga.faktura_id].status == "przyjeta"


def test_faktura_offline_po_przeniesieniu_pliku_idzie_do_ksef(conn, cfg, tmp_path):
    """Plik przeniesiony na inny katalog, a ścieżka w bazie przepisana przez `przeniesienie`: dosyłka wysyła fakturę
    z nowego miejsca, bo bierze ścieżkę z kolumny faktury, a nie z dziennika."""
    wynik = _offline_wynik(conn, cfg)
    oznacz_podmiot(conn)
    stary_katalog = wynik.sciezka_xml.parent
    nowy_katalog = tmp_path / "przeniesiony"
    nowy_katalog.mkdir()
    wynik.sciezka_xml.rename(nowy_katalog / wynik.sciezka_xml.name)
    przeniesienie.przepisz_sciezki(
        cfg, conn, str(stary_katalog), str(nowy_katalog), kontekst=kontekst_testowy(), proba=False
    )

    wysylki: list[str] = []
    with httpx.Client(transport=_zlicz_wysylki_faktur(wysylki)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wysylki) == 1
    assert [(w.faktura_id, w.status) for w in wyniki] == [(wynik.faktura_id, "przyjeta")]

def test_dosylka_po_429_na_wyslaniu_faktury_zostawia_probe_otwarta(conn, cfg, monkeypatch):
    """HTTP 429 (nawet z `Retry-After`) na POST-cie faktury nie jest
    ponawiany: jedna próba wysłania, żadnego czekania, a próba zostaje
    OTWARTA ze śladem o odmowie, czyli na dotychczasowej drodze do
    `ksef rozstrzygnij`."""
    sny: list[float] = []
    monkeypatch.setattr(ponawianie, "_spij", sny.append)
    posty_faktury: list[httpx.Request] = []

    def handler_429(request: httpx.Request) -> httpx.Response:
        if (
            request.url.path == f"/api/v2/sessions/online/{_SESSREF}/invoices"
            and request.method == "POST"
        ):
            posty_faktury.append(request)
            return httpx.Response(
                429,
                headers={"Retry-After": "30"},
                json={"status": {"code": 429, "description": "Too Many Requests"}},
            )
        return _mock_handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler_429)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    assert wynik.status == "offline"

    with httpx.Client(transport=httpx.MockTransport(handler_429)) as client:
        with pytest.raises(
            ksef_dosylka.KsefError, match=r"Wysyłka faktury odrzucona \(429\)"
        ):
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(posty_faktury) == 1
    assert sny == []
    proba = conn.execute("SELECT zakonczono_ts, szczegoly FROM proba_wysylki_ksef").fetchone()
    assert proba[0] is None
    assert "429" in proba[1]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_ponowienie'"
    ).fetchone()[0] == 0

def _offline_bez_srodowiska(conn, cfg) -> int:
    """Faktura offline sprzed migracji 0277: wystawiona, a potem kolumna środowiska wyzerowana."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    conn.execute("UPDATE faktura_sprzedazy SET srodowisko_offline = NULL WHERE id = ?", (wynik.faktura_id,))
    conn.commit()
    return wynik.faktura_id

def test_wiersz_bez_srodowiska_nie_zatrzymuje_partii(conn, cfg, monkeypatch):
    """Partia: faktura bez zapisanego środowiska (pierwsza) i faktura z 'test' (druga). Dawniej jedna
    pierwsza zatrzymywała CAŁĄ partię, także drugą, której nic nie brakuje. Teraz druga idzie do KSeF,
    a pierwsza zostaje offline z powodem i poleceniem, które środowisko zapisać.

    Ręcznie: jedna wysyłka (druga faktura), jeden wynik 'przyjeta', jeden 'pominieta'."""
    bez_srodowiska = _offline_bez_srodowiska(conn, cfg)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        z_srodowiskiem = faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        ).faktura_id

    wyslane = []

    def _wyslij(base_url, sesja, xml, client=None, conn=None):
        wyslane.append(xml)
        return _WynikPrzyjetyDosylka()

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyslane) == 1, "do KSeF idzie tylko faktura z pasującym środowiskiem"
    assert [(w.faktura_id, w.status) for w in wyniki] == [(z_srodowiskiem, "przyjeta"), (bez_srodowiska, "pominieta")]
    pominieta = wyniki[1]
    assert "nie ma zapisanego środowiska" in pominieta.powod_pominiecia
    assert f"--faktura-id {bez_srodowiska}" in pominieta.powod_pominiecia
    assert conn.execute(
        "SELECT status FROM faktura_sprzedazy WHERE id = ?", (bez_srodowiska,)
    ).fetchone()[0] == "offline"

def test_ustaw_srodowisko_offline_pozwala_wyslac_wiersz_sprzed_migracji(conn, cfg, monkeypatch):
    """Po zapisaniu środowiska ('test') faktura sprzed migracji idzie w zwykłej dosyłce, a zapis trafia do dziennika."""
    faktura_id = _offline_bez_srodowiska(conn, cfg)
    assert ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "test") == "test"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0] == 1

    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjetyDosylka())
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert [(w.faktura_id, w.status) for w in wyniki] == [(faktura_id, "przyjeta")]

def _offline_w_srodowisku_test(conn, cfg) -> int:
    """Faktura offline wystawiona z zapisanym 'test' (błąd do poprawienia, bo miała iść na 'prod')."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        return faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline", srodowisko="test", http=klient_wystawienia,
        ).faktura_id


def test_ustaw_srodowisko_offline_poprawia_zapis_dopoki_offline(conn, cfg):
    """Błędny zapis środowiska da się poprawić, dopóki faktura czeka na dosyłkę. Dosyłka idzie już
    tylko tam, gdzie stoi poprawka. Każda zmiana trafia do dziennika (liczymy wpisy przed i po).

    MUTACJA-DOWOD: przy warunku `srodowisko_offline IS NULL` zapis zostaje 'test' i asercja wynosi 'test'."""
    faktura_id = _offline_w_srodowisku_test(conn, cfg)
    wpisy_przed = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0]

    with pytest.raises(KsefError, match="stare środowisko 'test' -> nowe 'prod'"):
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod")
    assert ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod", potwierdzono_zmiane=True) == "prod"

    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] == "prod"
    wpisy_po = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0]
    assert wpisy_po == wpisy_przed + 1


def test_ustaw_srodowisko_offline_ten_sam_zapis_nic_nie_zmienia(conn, cfg):
    """Ponowny zapis tej samej wartości nie dopisuje wpisu do dziennika."""
    faktura_id = _offline_w_srodowisku_test(conn, cfg)
    wpisy_przed = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0]

    assert ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "test") == "test"

    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0] == wpisy_przed


def test_ustaw_srodowisko_offline_odmawia_przy_otwartej_probie(conn, cfg):
    """Otwarta próba to wysyłka, która mogła dojść do KSeF. Wtedy środowisko się nie zmienia."""
    faktura_id = _offline_w_srodowisku_test(conn, cfg)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    with transakcja(conn):
        ksef_proba.otworz_probe(conn, faktura_id, numer, "test")

    with pytest.raises(KsefError) as blad:
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod")
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] == "test"


def test_zmiana_zapisanego_srodowiska_bez_potwierdzenia_nic_nie_zmienia(conn, cfg):
    """Zmiana zapisanego 'test' na 'prod' bez potwierdzenia jest odmową z kodem i obu środowiskami w komunikacie.
    Ręcznie: zapisane 'test', żądane 'prod', potwierdzenie False -> wyjątek, kolumna 'test', wpis w dzienniku tylko
    z pierwszego zapisu (jeden)."""
    faktura_id = _offline_w_srodowisku_test(conn, cfg)
    with pytest.raises(KsefError) as blad:
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod")
    assert blad.value.kod == "ksef.srodowisko_zmiana_bez_potwierdzenia"
    assert "'test'" in str(blad.value) and "'prod'" in str(blad.value)
    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] == "test"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'"
    ).fetchone()[0] == 0


def test_zmiana_srodowiska_po_zamknietej_probie_odmawia_nawet_z_potwierdzeniem(conn, cfg):
    """Próba zamknięta (np. rozstrzygnięta jako 'nie doszła') też mogła dojść do KSeF w zapisanym środowisku, więc
    zmiana jest odmawiana również z potwierdzeniem. Ręcznie: jedna próba z zakończeniem, żądane 'prod'."""
    faktura_id = _offline_w_srodowisku_test(conn, cfg)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    with transakcja(conn):
        proba = ksef_proba.otworz_probe(conn, faktura_id, numer, "test")
        conn.execute(
            "UPDATE proba_wysylki_ksef SET zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), wynik = 'blad' WHERE id = ?",
            (proba,),
        )
    with pytest.raises(KsefError) as blad:
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod", potwierdzono_zmiane=True)
    assert blad.value.kod == "ksef.srodowisko_po_probie"
    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] == "test"


def test_brak_srodowiska_po_zamknietej_probie_uzupelnia_sie_srodowiskiem_proby(conn, cfg):
    """Faktura offline bez zapisanego środowiska ma zamkniętą próbę w 'test'. 'prod' jest odmową, bo próba poszła
    gdzie indziej, a 'test' się zapisuje: bez tego dosyłka pomijałaby tę fakturę zawsze."""
    faktura_id = _offline_bez_srodowiska(conn, cfg)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    with transakcja(conn):
        proba = ksef_proba.otworz_probe(conn, faktura_id, numer, "test")
        conn.execute(
            "UPDATE proba_wysylki_ksef SET zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), wynik = 'blad' WHERE id = ?",
            (proba,),
        )
    with pytest.raises(KsefError) as blad:
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "prod", potwierdzono_zmiane=True)
    assert blad.value.kod == "ksef.srodowisko_po_probie"

    assert ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "test") == "test"
    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] == "test"


def test_ustaw_srodowisko_offline_odmawia_bez_statusu_offline_i_zlego_srodowiska(conn, cfg):
    faktura_id = _offline_bez_srodowiska(conn, cfg)
    with pytest.raises(KsefError, match="musi być test albo prod"):
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "dev")

    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (faktura_id,))
    conn.commit()
    with pytest.raises(KsefError, match="tylko dla faktur czekających na dosyłkę"):
        ksef_dosylka.ustaw_srodowisko_offline(conn, faktura_id, "test")
    assert conn.execute(
        "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0] is None


def _status_faktury(conn, faktura_id: int) -> str:
    return conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]


def _otwarte_proby(conn, faktura_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL",
        (faktura_id,),
    ).fetchone()[0]


def _wyslij_440_dla_pierwszej(monkeypatch, wyslane: list[str]) -> None:
    """Atrapa KSeF: pierwsza wysyłka w partii dostaje odpowiedź 440 (duplikat), kolejne są przyjęte.
    Każda przyjęta faktura ma własny numer KSeF, bo kolumna nr_ksef jest unikalna."""

    def _wyslij(base_url, sesja, xml, client=None, conn=None):
        wyslane.append(xml)
        if len(wyslane) == 1:
            raise KsefError(
                "KSeF uznał fakturę za duplikat (kod 440): w KSeF jest już faktura o tym numerze.",
                kod=ksef_proba.KOD_DUPLIKATU_W_KSEF,
            )
        return type("WynikPrzyjety", (_WynikPrzyjetyDosylka,), {"nr_ksef": f"DOSYLKA-KSEF-{len(wyslane):04d}"})()

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))


def test_440_w_partii_nie_zatrzymuje_dosylki_nastepnych(conn, cfg, monkeypatch):
    """Dawniej wyjątek z 440 przerywał całą partię, więc faktury po nim zostawały offline. Teraz ta jedna
    faktura zostaje offline z otwartą próbą i powodem, a reszta partii idzie do KSeF.

    Ręcznie: trzy faktury offline (test), pierwsza dostaje 440, dwie kolejne przyjęte; zapisane właśnie tak."""
    pierwsza = _offline_w_srodowisku_test(conn, cfg)
    druga = _offline_w_srodowisku_test(conn, cfg)
    trzecia = _offline_w_srodowisku_test(conn, cfg)
    wyslane: list[str] = []
    _wyslij_440_dla_pierwszej(monkeypatch, wyslane)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    assert len(wyslane) == 3
    assert {w.faktura_id: w.status for w in wyniki} == {pierwsza: "pominieta", druga: "przyjeta", trzecia: "przyjeta"}
    powod = next(w.powod_pominiecia for w in wyniki if w.faktura_id == pierwsza)
    assert "440" in powod and "odrzuc-numer-zajety" in powod
    assert _status_faktury(conn, pierwsza) == "offline"
    assert _otwarte_proby(conn, pierwsza) == 1
    assert conn.execute(
        "SELECT szczegoly FROM proba_wysylki_ksef WHERE faktura_id = ?", (pierwsza,)
    ).fetchone()[0].startswith(ksef_proba.KOD_DUPLIKATU_W_KSEF + ":")


def test_otwarta_proba_440_nie_blokuje_kolejnej_dosylki_po_odrzuceniu(conn, cfg, monkeypatch):
    """Próba z 440 zostaje otwarta, więc jej faktura czeka, ale NASTĘPNA faktura offline idzie w kolejnej
    dosyłce (bez wyjątku w partii). Po odrzuceniu jako zajęty numer pierwsza faktura jest 'odrzucona' i
    nie wraca do dosyłki.

    Ręcznie: partia 1 = faktura zajęta (440); partia 2 = nowa faktura przyjeta, zajęta pominita; po
    odrzuceniu partia 3 = jedna nowa faktura przyjeta, bez zajętej."""
    zajeta = _offline_w_srodowisku_test(conn, cfg)
    wyslane: list[str] = []
    _wyslij_440_dla_pierwszej(monkeypatch, wyslane)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert _status_faktury(conn, zajeta) == "offline"

    kolejna = _offline_w_srodowisku_test(conn, cfg)
    wyslane.clear()
    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjetyDosylka())
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert {w.faktura_id: w.status for w in wyniki} == {kolejna: "przyjeta", zajeta: "pominieta"}

    proba = conn.execute(
        "SELECT id FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (zajeta,)
    ).fetchone()[0]
    ksef_rozstrzygnij.odrzuc_numer_zajety(
        conn, proba, uzasadnienie="Pod numerem jest faktura innej firmy, sprawdzone w aplikacji KSeF.",
        potwierdzono=True,
    )
    assert _status_faktury(conn, zajeta) == "odrzucona"

    nastepna = _offline_w_srodowisku_test(conn, cfg)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert [(w.faktura_id, w.status) for w in wyniki] == [(nastepna, "przyjeta")]


def test_otwarta_proba_bez_440_nadal_zatrzymuje_cala_partie(conn, cfg):
    """Wyjątek od zasady jest wąski: otwarta próba bez odpowiedzi 440 (stan nieznany) blokuje partie jak dotad."""
    niepewna = _offline_w_srodowisku_test(conn, cfg)
    _offline_w_srodowisku_test(conn, cfg)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (niepewna,)).fetchone()[0]
    with transakcja(conn):
        ksef_proba.otworz_probe(conn, niepewna, numer, "test")

    with pytest.raises(KsefError) as blad:
        ksef_dosylka.dosylka(cfg, conn, srodowisko="test")
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"


def test_500_na_otwarcie_sesji_nie_zostawia_proby_i_kolejny_bieg_wysyla_obie(conn, cfg):
    """Sesja, której KSeF nie otworzył (500 na POST /sessions/online), nie zostawia otwartej próby: żadna faktura
    nie wyszła. Kolejny bieg dosyłki wysyła obie faktury offline."""
    pierwsza = _offline_w_srodowisku_test(conn, cfg)
    druga = _offline_w_srodowisku_test(conn, cfg)
    sesja_odrzucona = [True]
    wyslane_faktury: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/sessions/online") and sesja_odrzucona[0]:
            return httpx.Response(500, json={"status": {"code": 500, "description": "blad"}})
        if request.method == "POST" and request.url.path.endswith("/invoices"):
            wyslane_faktury.append(request.url.path)
        return _mock_handler(request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KsefError):
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert _otwarte_proby(conn, pierwsza) == 0
    assert _otwarte_proby(conn, druga) == 0
    assert wyslane_faktury == []

    sesja_odrzucona[0] = False
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert len(wyslane_faktury) == 2
    assert {w.faktura_id: w.status for w in wyniki} == {pierwsza: "przyjeta", druga: "przyjeta"}


def _brak_pliku_xml(conn, faktura_id: int) -> None:
    """Usuwa plik XML faktury, żeby jej treści nie dało się ustalić (pozycja partii zostaje „pominieta")."""
    Path(conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]).unlink()


def test_ostrzezenie_bezpieczenstwa_nie_ginie_gdy_pierwsza_faktura_partii_pominieta(conn, cfg, monkeypatch):
    """Ostrzeżenie o sekrecie (np. hasło do .p12 jawnym tekstem) dostaje pierwsza POZYCJA, która została wysłana.
    Pozycja „pominieta” nie zajmuje tego miejsca, więc ostrzeżenie idzie do pierwszej przyjętej faktury."""
    pominieta = _offline_w_srodowisku_test(conn, cfg)
    _brak_pliku_xml(conn, pominieta)
    przyjeta = _offline_w_srodowisku_test(conn, cfg)
    monkeypatch.setattr(
        ksef_dosylka.ksef_auth,
        "uwierzytelnij",
        lambda *a, **k: SimpleNamespace(ostrzezenia_bezpieczenstwa=("Hasło do .p12 zapisane jawnym tekstem.",)),
    )
    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjetyDosylka())
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)

    po_id = {w.faktura_id: w for w in wyniki}
    assert po_id[pominieta].status == "pominieta"
    assert po_id[pominieta].ostrzezenia_bezpieczenstwa == ()
    assert po_id[przyjeta].ostrzezenia_bezpieczenstwa == ("Hasło do .p12 zapisane jawnym tekstem.",)


def test_blad_polaczenia_przed_wyslaniem_to_ksef_error_z_numerem_faktury(conn, cfg, monkeypatch):
    """Zerwane połączenie przed POST-em faktury: nic nie wyszło i nie ma otwartej próby. CLI łapie KsefError,
    więc komunikat ma nazwać fakturę i powiedzieć, że nie wyszła, zamiast pokazać surowy wyjątek httpx."""
    faktura = _offline_w_srodowisku_test(conn, cfg)
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura,)).fetchone()[0]

    def wyslij(*args, przed_wyslaniem, **kwargs):
        raise httpx.ConnectError("zerwane przed POST-em", request=httpx.Request("POST", "https://ksef.test"))

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", wyslij)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(KsefError) as wyjatek:
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    assert wyjatek.value.kod == "ksef.wyslij"
    komunikat = str(wyjatek.value)
    assert numer in komunikat
    assert "nie wyszła do KSeF" in komunikat
    assert isinstance(wyjatek.value.__cause__, httpx.ConnectError)
    assert _status_faktury(conn, faktura) == "offline"


def test_pominieta_faktura_mowi_ze_nie_wyszla_i_ze_termin_biegnie(conn, cfg, monkeypatch):
    """Komunikat dosyłki dla faktury offline, która nigdy nie wyszła, musi to powiedzieć wprost i wskazać,
    co zrobić, bo użytkownik może uznać, że faktura jest już w KSeF."""
    faktura = _offline_w_srodowisku_test(conn, cfg)
    _brak_pliku_xml(conn, faktura)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test", http=client)
    powod = next(w.powod_pominiecia for w in wyniki if w.faktura_id == faktura)
    assert "nie została wysłana do KSeF" in powod
    assert "termin" in powod


@pytest.fixture
def baza_ksiegowa(tmp_path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg_ksiegowy(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _zbuduj_dane_1000(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="zw"),
        ),
    )


def _saldo_kpir_faktury(conn, faktura_id: int) -> Decimal:
    """Suma kolumn 9 i 10 wszystkich wpisów KPiR tej faktury: przychód stoi w księdze, dopóki nie wynosi zero."""
    wiersze = conn.execute(
        "SELECT kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchall()
    return sum((Decimal(str(k9)) + Decimal(str(k10)) for k9, k10 in wiersze), Decimal("0"))


def test_odrzucona_przy_dosylce_traci_ujecie_po_przerwanym_stornie(baza_ksiegowa, cfg_ksiegowy, monkeypatch):
    """Faktura offline 1000,00 netto ujęta w KPiR i w rejestrze VAT, odrzucona przez KSeF przy dosyłce. Storno
    przerwano (KeyboardInterrupt po zapisie odrzucenia), więc ujęcie stoi. Następna dosyłka, bez żadnej faktury
    offline do wysłania, zdejmuje je: saldo kolumn 9 i 10 wynosi 0,00 i wiersza rejestru VAT nie ma.

    Ręcznie: 1000,00 (przychód) + (-1000,00) (storno) = 0,00. Przed poprawką druga dosyłka kończy się od razu,
    bo nie ma faktur offline, więc saldo zostaje 1000,00, a wiersz rejestru VAT na miejscu."""
    kontekst = kontekst_testowy()
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg_ksiegowy, baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg_ksiegowy, baza_ksiegowa, _zbuduj_dane_1000, kontekst=kontekst, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    faktura_id = wynik.wystawienie.faktura_id
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")

    oryginalny_storno = uslugi_ksef._storno_przy_odrzuceniu
    przerwij = [True]

    def storno(cfg_, conn_, id_faktury):
        if przerwij[0]:
            raise KeyboardInterrupt
        oryginalny_storno(cfg_, conn_, id_faktury)

    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzuconyDosylka())
    )
    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", storno)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(KeyboardInterrupt):
            uslugi_ksef.dosylka_i_eksportuj(
                cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client, kontekst=kontekst
            )
    assert _status_faktury(baza_ksiegowa, faktura_id) == "odrzucona"
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")

    przerwij[0] = False
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        pozycje = uslugi_ksef.dosylka_i_eksportuj(
            cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client, kontekst=kontekst
        )

    assert [(p.dosylka.faktura_id, p.dosylka.status, p.dosylka.storno_nieudane) for p in pozycje] == [
        (faktura_id, "odrzucona", None)
    ]
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("0")
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0



def test_odmowa_dosylki_przed_wysylka_nie_zdejmuje_zywego_ujecia(baza_ksiegowa, cfg_ksiegowy, monkeypatch):
    """Odrzucona offline faktura 1000,00 netto, której storno przerwano, ma ujęcie w księgach. Następna dosyłka odmawia
    przed pierwszą wysyłką (uwierzytelnienie), więc nic nie zostało wysłane i nic nie wolno zmienić: saldo kolumn 9 i 10
    zostaje 1000,00, a odmowa wraca wyjątkiem. Przed poprawką storno szło przed dosyłką, więc odmowa zdejmowała ujęcie
    bez słowa i saldo wynosiło 0,00.

    Ręcznie: 1000,00 (przychód) i brak storna, bo dosyłka odmówiła przed storno: saldo 1000,00."""
    kontekst = kontekst_testowy()
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg_ksiegowy, baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg_ksiegowy, baza_ksiegowa, _zbuduj_dane_1000, kontekst=kontekst, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    faktura_id = wynik.wystawienie.faktura_id

    przerwij = [True]
    oryginalny_storno = uslugi_ksef._storno_przy_odrzuceniu

    def storno(cfg_, conn_, id_faktury):
        if przerwij[0]:
            raise KeyboardInterrupt
        oryginalny_storno(cfg_, conn_, id_faktury)

    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzuconyDosylka())
    )
    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", storno)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(KeyboardInterrupt):
            uslugi_ksef.dosylka_i_eksportuj(
                cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client, kontekst=kontekst
            )
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")

    przerwij[0] = False

    def odmowa_przed_wysylka(*args, **kwargs):
        raise KsefError("uwierzytelnienie nieważne, zaloguj się ponownie", kod="ksef.uwierzytelnienie")

    monkeypatch.setattr(ksef_dosylka, "dosylka", odmowa_przed_wysylka)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(KsefError):
            uslugi_ksef.dosylka_i_eksportuj(
                cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client, kontekst=kontekst
            )

    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")
    assert [f.faktura_id for f in uslugi_faktury.odrzucone_z_zywym_ujeciem(baza_ksiegowa)] == [faktura_id]


def _zaksiegowana_offline_1000(conn, cfg):
    """Faktura offline 1000,00 netto ujęta w KPiR i rejestrze VAT. Zwraca id faktury."""
    kontekst = kontekst_testowy()
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as klient_wystawienia:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane_1000, kontekst=kontekst, rok=2026,
            nabywca_nip="1111111111", tryb="offline", http=klient_wystawienia,
        )
    return wynik.wystawienie.faktura_id


_UZASADNIENIE_ZAJETY = "Pod numerem jest faktura innej firmy, sprawdzone w aplikacji KSeF."


def test_numer_zajety_zdejmuje_ujecie_w_tym_samym_wywolaniu(baza_ksiegowa, cfg_ksiegowy, monkeypatch):
    """Faktura offline 1000,00 netto ujęta w KPiR i rejestrze VAT dostaje 440 (numer zajęty przez inny
    dokument). `odrzuc_numer_zajety` zdejmuje ujęcie w tym samym wywołaniu: saldo kolumn 9 i 10 wynosi 0,00, wiersza
    rejestru VAT nie ma, a wynik nie niesie błędu storna ani eksportu.

    Ręcznie: 1000,00 (przychód) + (-1000,00) (storno) = 0,00. Przed poprawką odrzucenie nie ruszało ksiąg, więc saldo
    zostawało 1000,00, a karta odrzuconej faktury wisiała w Skrzynce."""
    kontekst = kontekst_testowy()
    faktura_id = _zaksiegowana_offline_1000(baza_ksiegowa, cfg_ksiegowy)
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")
    _wyslij_440_dla_pierwszej(monkeypatch, [])
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        ksef_dosylka.dosylka(cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client)
    assert _status_faktury(baza_ksiegowa, faktura_id) == "offline"
    proba_id = baza_ksiegowa.execute(
        "SELECT id FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (faktura_id,)
    ).fetchone()[0]

    wynik = uslugi_ksef.odrzuc_numer_zajety(
        cfg_ksiegowy, baza_ksiegowa, kontekst=kontekst, proba_id=proba_id,
        uzasadnienie=_UZASADNIENIE_ZAJETY, potwierdzono=True,
    )

    assert wynik.wynik == "odrzucona"
    assert wynik.storno_nieudane is None
    assert wynik.blad_eksportu is None
    assert _status_faktury(baza_ksiegowa, faktura_id) == "odrzucona"
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("0")
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0


def test_nieudane_storno_przy_numerze_zajetym_zdejmuje_sie_zdejmij_ujecie(baza_ksiegowa, cfg_ksiegowy, monkeypatch):
    """Storno po 440 pada (zamknięty miesiąc): odrzucenie zostaje, ujęcie stoi, a wynik niesie powód. Gdy
    przeszkoda minie, `zdejmij_ujecie_odrzuconej` zdejmuje ujęcie jednym wywołaniem, bez ponownej wysyłki.

    Przed poprawką `odrzuc_numer_zajety` nie wołał storna wcale, więc ta droga nie istniała."""
    kontekst = kontekst_testowy()
    faktura_id = _zaksiegowana_offline_1000(baza_ksiegowa, cfg_ksiegowy)
    _wyslij_440_dla_pierwszej(monkeypatch, [])
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        ksef_dosylka.dosylka(cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client)
    proba_id = baza_ksiegowa.execute(
        "SELECT id FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (faktura_id,)
    ).fetchone()[0]

    oryginalny_storno = uslugi_ksef._storno_przy_odrzuceniu

    def storno_pada(*args, **kwargs):
        raise RuntimeError("zamknięty miesiąc KPiR")

    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", storno_pada)
    wynik = uslugi_ksef.odrzuc_numer_zajety(
        cfg_ksiegowy, baza_ksiegowa, kontekst=kontekst, proba_id=proba_id,
        uzasadnienie=_UZASADNIENIE_ZAJETY, potwierdzono=True,
    )

    assert wynik.storno_nieudane is not None and "zamknięty miesiąc KPiR" in wynik.storno_nieudane
    assert _status_faktury(baza_ksiegowa, faktura_id) == "odrzucona"
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")

    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", oryginalny_storno)
    zdjecie = uslugi_ksef.zdejmij_ujecie_odrzuconej(cfg_ksiegowy, baza_ksiegowa, kontekst=kontekst, faktura_id=faktura_id)

    assert zdjecie.blad_eksportu is None
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("0")
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0


def test_zdejmij_ujecie_odmawia_dla_faktury_przyjetej(baza_ksiegowa, cfg_ksiegowy, monkeypatch):
    """Faktura przyjęta przez KSeF nie traci ujęcia: `zdejmij_ujecie_odrzuconej` odmawia, a księgi zostają bez
    zmian."""
    kontekst = kontekst_testowy()
    faktura_id = _zaksiegowana_offline_1000(baza_ksiegowa, cfg_ksiegowy)
    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjetyDosylka())
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        ksef_dosylka.dosylka(cfg_ksiegowy, baza_ksiegowa, srodowisko="test", http=client)
    assert _status_faktury(baza_ksiegowa, faktura_id) == "przyjeta"

    with pytest.raises(KsefError, match="odrzuconej") as blad:
        uslugi_ksef.zdejmij_ujecie_odrzuconej(cfg_ksiegowy, baza_ksiegowa, kontekst=kontekst, faktura_id=faktura_id)

    assert blad.value.kod == "ksef.zdejmij_ujecie"
    assert _saldo_kpir_faktury(baza_ksiegowa, faktura_id) == Decimal("1000.00")
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 1
