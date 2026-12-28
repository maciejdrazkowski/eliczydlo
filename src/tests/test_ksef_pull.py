"""Testy ksef.pull: idempotencja, kwarantanna XSD, ciągłość pobierania
(HWM), eksport CSV — na zmockowanym transporcie httpx (żadnego
prawdziwego ruchu; E2E prawdziwe w test_ksef_e2e.py)."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import KsefError, NieprawidloweDaneError
from eliczydlo.core import config, db
from eliczydlo.core import plik_wyniku
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.klienci import sesja as klienci_sesja
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import harmonogram
from eliczydlo.uslugi.zakup_kwarantanna import wymagaj_xsd_zakupu
from tests.conftest import oznacz_podmiot


def _eksportuj_csv(cfg, conn):
    """Zapis indeksu faktur zakupu z bazy na dysk, tak jak po pobraniu."""
    sciezka = ksef_pull.sciezka_csv(cfg)
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(ksef_pull.csv_faktur_zakupu(cfg, conn))
    return sciezka


def _pull(cfg, **kwargs):
    """`ksef.pull.pull` dostaje połączenie od wołającego
    test otwiera je tak jak klient: zmigrowana baza pod `cfg`."""
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        return ksef_pull.pull(cfg, conn, **kwargs)
    finally:
        conn.close()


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
# BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość
# (spakowany katalog schem) — ten sam katalog, wobec którego walidowała
# kwarantanna XSD niżej, więc jawne podawanie było zbędne.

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

FAKTURA_FA3_SZABLON = """<?xml version="1.0" encoding="UTF-8"?>
<Faktura xmlns:etd="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">
\t<Naglowek>
\t\t<KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza>
\t\t<WariantFormularza>3</WariantFormularza>
\t\t<DataWytworzeniaFa>2026-08-01T00:00:00Z</DataWytworzeniaFa>
\t\t<SystemInfo>TestSuite</SystemInfo>
\t</Naglowek>
\t<Podmiot1>
\t\t<DaneIdentyfikacyjne>
\t\t\t<NIP>{nip_sprzedawcy}</NIP>
\t\t\t<Nazwa>Testowy Sprzedawca</Nazwa>
\t\t</DaneIdentyfikacyjne>
\t\t<Adres>
\t\t\t<KodKraju>PL</KodKraju>
\t\t\t<AdresL1>ul. Testowa 1</AdresL1>
\t\t\t<AdresL2>00-001 Warszawa</AdresL2>
\t\t</Adres>
\t</Podmiot1>
\t<Podmiot2>
\t\t<DaneIdentyfikacyjne>
\t\t\t<NIP>1122003017</NIP>
\t\t\t<Nazwa>kowalski.example</Nazwa>
\t\t</DaneIdentyfikacyjne>
\t\t<Adres>
\t\t\t<KodKraju>PL</KodKraju>
\t\t\t<AdresL1>ul. Nabywcy 1</AdresL1>
\t\t\t<AdresL2>00-002 Gdańsk</AdresL2>
\t\t</Adres>
\t\t<JST>2</JST>
\t\t<GV>2</GV>
\t</Podmiot2>
\t<Fa>
\t\t<KodWaluty>PLN</KodWaluty>
\t\t<P_1>2026-08-01</P_1>
\t\t<P_1M>Warszawa</P_1M>
\t\t<P_2>{numer_faktury}</P_2>
\t\t<P_13_1>100.00</P_13_1>
\t\t<P_14_1>23.00</P_14_1>
\t\t<P_15>123.00</P_15>
\t\t<Adnotacje>
\t\t\t<P_16>2</P_16>
\t\t\t<P_17>2</P_17>
\t\t\t<P_18>2</P_18>
\t\t\t<P_18A>2</P_18A>
\t\t\t<Zwolnienie>
\t\t\t\t<P_19N>1</P_19N>
\t\t\t</Zwolnienie>
\t\t\t<NoweSrodkiTransportu>
\t\t\t\t<P_22N>1</P_22N>
\t\t\t</NoweSrodkiTransportu>
\t\t\t<P_23>2</P_23>
\t\t\t<PMarzy>
\t\t\t\t<P_PMarzyN>1</P_PMarzyN>
\t\t\t</PMarzy>
\t\t</Adnotacje>
\t\t<RodzajFaktury>VAT</RodzajFaktury>
\t\t<FaWiersz>
\t\t\t<NrWierszaFa>1</NrWierszaFa>
\t\t\t<P_7>Usługa testowa</P_7>
\t\t\t<P_8A>szt</P_8A>
\t\t\t<P_8B>1.00</P_8B>
\t\t\t<P_9A>100.00</P_9A>
\t\t\t<P_11>100.00</P_11>
\t\t\t<P_12>23</P_12>
\t\t</FaWiersz>
\t</Fa>
</Faktura>
"""

XML_ZLAMANY = b"<?xml version='1.0'?><NieFaktura>brak wymaganych elementow</NieFaktura>"


def _fa3_xml(nip_sprzedawcy: str, numer_faktury: str) -> bytes:
    return FAKTURA_FA3_SZABLON.format(
        nip_sprzedawcy=nip_sprzedawcy, numer_faktury=numer_faktury
    ).encode("utf-8")


def _meta(ksef_number: str, invoice_number: str, seller_nip: str, permanent_storage_date: str) -> dict:
    return {
        "ksefNumber": ksef_number,
        "invoiceNumber": invoice_number,
        "issueDate": "2026-08-01",
        "invoicingDate": "2026-08-01T10:00:00+00:00",
        "acquisitionDate": "2026-08-01T10:00:05+00:00",
        "permanentStorageDate": permanent_storage_date,
        "seller": {"nip": seller_nip, "name": "Testowy Sprzedawca"},
        "buyer": {"identifier": {"type": "Nip", "value": "1122003017"}, "name": "kowalski.example"},
        "netAmount": 100.0,
        "vatAmount": 23.0,
        "grossAmount": 123.0,
        "currency": "PLN",
        "invoicingMode": "Online",
        "invoiceType": "Vat",
    }


@pytest.fixture(autouse=True)
def _staly_zegar_pull(monkeypatch):
    """„Teraz" pull-u przypięte do ustalonej chwili.

    `pull` sprawdza zakres `[data_rozpoczecia albo HWM, teraz]` w oknach po
    `_OKNO_MAX_DNI` (85) dni. Z prawdziwym zegarem liczba okien rośnie z
    datą biegu: po 85 dniach od `data_rozpoczecia` zakres od niej
    dzieli się na dwa okna i asercje o liczbie zapytań padały, choć program
    liczył dobrze. Zegar tylko w module `ksef.pull` — certyfikat i tokeny
    atrapy dalej liczą się od prawdziwego czasu."""

    class _StalyZegar(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 8, 26, 12, 0, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(ksef_pull, "datetime", _StalyZegar)


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    return config.wczytaj(tmp_path)


def _wygeneruj_p12(haslo: bytes | None):
    """Duplikat `test_core_sekrety.py::_wygeneruj_p12` — czwarty plik,
    czwarta warstwa (`ksef.pull`), własna mała kopia."""
    from cryptography import x509 as _x509
    from cryptography.hazmat.primitives import hashes as _hashes
    from cryptography.hazmat.primitives import serialization as _serialization
    from cryptography.hazmat.primitives.asymmetric import rsa as _rsa
    from cryptography.hazmat.primitives.serialization import pkcs12 as _pkcs12
    from cryptography.x509.oid import NameOID as _NameOID

    klucz = _rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = _x509.Name([_x509.NameAttribute(_NameOID.COMMON_NAME, "Test")])
    cert = (
        _x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(_x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(klucz, _hashes.SHA256())
    )
    return _pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=klucz,
        cert=cert,
        cas=None,
        encryption_algorithm=(
            _serialization.BestAvailableEncryption(haslo) if haslo else _serialization.NoEncryption()
        ),
    )


@pytest.fixture
def cfg_z_jawnym_haslem_p12(tmp_path):
    """Wariant `cfg` z PRAWDZIWYM katalogiem sekretów i realnym
    `ksef-test.p12` zaszyfrowanym hasłem jawnym w `secrets.toml` — jedyny
    sposób, żeby `pull` w ogóle dotarł do `core.sekrety.wczytaj_
    certyfikat_ksef` (bez pliku pada na fallback self-signed)."""
    sekrety_dir = tmp_path / "sekrety"
    podmiot = sekrety_dir / "1122003017"
    podmiot.mkdir(parents=True)
    (podmiot / "ksef-test.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (podmiot / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_test = "tajne-haslo"\n', encoding="utf-8"
    )
    toml = f"""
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
katalog = "{sekrety_dir.as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://mock-ksef-test/api/v2"
"""
    (tmp_path / "config.toml").write_text(toml, encoding="utf-8")
    return config.wczytaj(tmp_path)


def _auth_handlers(request: httpx.Request) -> httpx.Response | None:
    """Zwraca odpowiedź dla wywołań łańcucha auth i dla identyfikatorów zbiorczych (faktury
    testowe ich nie mają), albo None, jeśli to nie jest takie wywołanie (wołający obsługuje resztę)."""
    if "/collective-identifiers/" in request.url.path:
        return httpx.Response(200, json={"collectiveIdentifiers": [], "invoices": []})
    przyszlosc = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
    if request.url.path.endswith("/auth/challenge"):
        return httpx.Response(200, json={"challenge": "x", "timestamp": "2026-01-01T00:00:00Z"})
    if request.url.path.endswith("/auth/xades-signature"):
        return httpx.Response(
            200, json={"referenceNumber": "REF-1", "authenticationToken": {"token": "auth-tok"}}
        )
    if request.url.path.endswith("/auth/REF-1"):
        return httpx.Response(200, json={"status": {"code": 200}})
    if request.url.path.endswith("/auth/token/redeem"):
        return httpx.Response(
            200,
            json={
                "accessToken": {"token": "access-tok", "validUntil": przyszlosc},
                "refreshToken": {
                    "token": "refresh-tok",
                    "validUntil": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
                },
            },
        )
    return None


@pytest.mark.parametrize(
    "wartosc, oczekiwany",
    [
        (100.0, "100.00"),
        (0.0, "0.00"),
        (1234.5, "1234.50"),
        (19.99, "19.99"),  # klasyczny artefakt IEEE-754 (19.9899999...) — bez drift
        (1000.10, "1000.10"),
    ],
)
def test_kwota_z_json_bez_dryfu_precyzji(wartosc: float, oczekiwany: str):
    """`float` z `httpx.Response.json` musi wylądować
    jako `Decimal` do grosza, bezstratnie — nigdy z artefaktem typu
    "19.990000000000002" (patrz `ksef.pull._kwota_z_json`)."""
    assert ksef_pull._kwota_z_json(wartosc) == oczekiwany


def test_pull_pobiera_nowa_fakture_i_jest_idempotentny(cfg):
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta("1111111111-20260801-010080615740-A1", "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")

    zapytania_metadanych = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal zapytania_metadanych
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            zapytania_metadanych += 1
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2026-08-02T00:00:00+00:00", "invoices": [meta]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta['ksefNumber']}"):
            hash_b64 = base64.b64encode(hashlib.sha256(xml_bytes).digest()).decode()
            return httpx.Response(
                200, content=xml_bytes, headers={"content-type": "application/xml", "x-ms-meta-hash": hash_b64}
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))

    wynik1 = _pull(cfg, srodowisko="test", client=client)
    assert wynik1.nowe == [meta["ksefNumber"]]
    assert wynik1.kwarantanna == []
    assert wynik1.juz_znane_pominiete == 0

    sciezka_xml = cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / f"{meta['ksefNumber']}.xml"
    assert sciezka_xml.exists()
    assert sciezka_xml.read_bytes() == xml_bytes

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM faktura_zakupu WHERE nr_ksef = ?", (meta["ksefNumber"],)).fetchone()
    assert row["status_walidacji_xsd"] == "ok"
    assert row["hash_sha256_zgodny"] == 1
    assert row["sprzedawca_nip"] == "1111111111"
    # Netto/vat/brutto
    # wchodzą tu jako `float` z `httpx.Response.json` (meta["netAmount"]
    # itd.) — muszą wylądować w bazie jako TEXT/Decimal do grosza
    # ("100.00", nie "100.0"), nie jako REAL.
    typy = conn.execute(
        "SELECT typeof(netto), typeof(vat), typeof(brutto) FROM faktura_zakupu WHERE nr_ksef = ?",
        (meta["ksefNumber"],),
    ).fetchone()
    assert tuple(typy) == ("text", "text", "text")
    assert (row["netto"], row["vat"], row["brutto"]) == ("100.00", "23.00", "123.00")

    # Ta sama faktura ma równolegle wejść do rejestru dokumentów.
    # Rejestr, który omija najczęstszą drogę wejścia dokumentu, nie
    # wykryje duplikatu wtedy, kiedy to jedyny moment, gdy się to liczy:
    # gdy ta sama faktura przyjdzie jeszcze raz PDF-em na maila.
    dokument = conn.execute(
        "SELECT * FROM dokument WHERE nr_ksef = ?", (meta["ksefNumber"],)
    ).fetchone()
    assert dokument is not None, "pobrana faktura nie trafiła do rejestru dokumentów"
    assert dokument["encja_typ"] == "faktura_zakupu"
    assert dokument["encja_id"] == row["id"]
    assert dokument["zrodlo"] == "ksef"
    assert dokument["rozmiar_bajtow"] == len(xml_bytes)
    # Skrót LOKALNY, policzony z pliku — nie przepisany z nagłówka KSeF.
    assert dokument["hash_sha256"] == base64.b64encode(
        hashlib.sha256(xml_bytes).digest()
    ).decode()
    conn.close()

    eksport_csv = cfg.sciezka("eksport") / "faktury-zakup.csv"
    assert eksport_csv.exists()
    assert meta["ksefNumber"] in eksport_csv.read_text(encoding="utf-8")

    # Drugi pull: ta sama faktura NIE jest pobierana ponownie (idempotencja) —
    # metadane query wciąż wywoływane (żeby zobaczyć co nowe), ale GET XML nie.
    wynik2 = _pull(cfg, srodowisko="test", client=client)
    assert wynik2.nowe == []
    assert wynik2.juz_znane_pominiete == 1
    assert zapytania_metadanych == 2  # jedno na pull

    conn = db.polacz(cfg.sciezka("baza_danych"))
    ile_dokumentow = conn.execute(
        "SELECT count(*) FROM dokument WHERE nr_ksef = ?", (meta["ksefNumber"],)
    ).fetchone()[0]
    conn.close()
    assert ile_dokumentow == 1, "drugi pull nie może dołożyć drugiego wiersza rejestru"


def test_pull_niesie_ostrzezenie_bezpieczenstwa_z_sesji(cfg_z_jawnym_haslem_p12, capsys):
    """: `uwierzytelnij` w `pull` biegnie RAZ, przed pętlą po
    oknach czasowych — ostrzeżenie o haśle `.p12` jawnym tekstem musi
    dotrzeć do wołającego przez `WynikPull.ostrzezenia_bezpieczenstwa`,
    nie `print` (bliźniak / tej samej rodziny co test_ksef_
    dosylka.py::test_dosylka_niesie_ostrzezenie_bezpieczenstwa_na_
    pierwszej_pozycji — tu nie ma listy do rozdzielania, `WynikPull`
    jest jeden na całe wywołanie)."""

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": None, "invoices": []},
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))

    wynik = _pull(cfg_z_jawnym_haslem_p12, srodowisko="test", client=client)

    assert wynik.ostrzezenia_bezpieczenstwa
    assert len(wynik.ostrzezenia_bezpieczenstwa) == 1
    ostrzezenie = wynik.ostrzezenia_bezpieczenstwa[0]
    assert "jawnym tekstem" in ostrzezenie
    assert "tajne-haslo" not in ostrzezenie
    assert capsys.readouterr().out == ""


def test_pull_niezgodna_ze_schema_trafia_do_kwarantanny_nie_przerywa(cfg):
    meta_zla = _meta("2222222222-20260801-010080615740-B2", "FV/ZLA", "2222222222", "2026-08-02T00:00:00+00:00")
    xml_dobrej = _fa3_xml("3333333333", "FV/DOBRA")
    meta_dobra = _meta("3333333333-20260801-010080615740-C3", "FV/DOBRA", "3333333333", "2026-08-02T00:00:00+00:00")

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": None, "invoices": [meta_zla, meta_dobra]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta_zla['ksefNumber']}"):
            return httpx.Response(200, content=XML_ZLAMANY, headers={"content-type": "application/xml"})
        if request.url.path.endswith(f"/invoices/ksef/{meta_dobra['ksefNumber']}"):
            return httpx.Response(200, content=xml_dobrej, headers={"content-type": "application/xml"})
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    wynik = _pull(cfg, srodowisko="test", client=client)

    assert wynik.kwarantanna == [meta_zla["ksefNumber"]]
    assert wynik.nowe == [meta_dobra["ksefNumber"]]  # zła faktura nie zablokowała dobrej

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    zla = conn.execute(
        "SELECT status_walidacji_xsd, bledy_walidacji_xsd FROM faktura_zakupu WHERE nr_ksef = ?",
        (meta_zla["ksefNumber"],),
    ).fetchone()
    assert zla["status_walidacji_xsd"] == "blad"
    assert zla["bledy_walidacji_xsd"]  # niepuste — jest co raportować
    conn.close()

    # oryginał zapisany mimo błędu walidacji — dowód nienaruszony
    sciezka = cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / f"{meta_zla['ksefNumber']}.xml"
    assert sciezka.read_bytes() == XML_ZLAMANY


SKROT_OBCY = base64.b64encode(hashlib.sha256(b"inny plik").digest()).decode()
HWM_PIERWSZY = "2026-08-10T00:00:00+00:00"


def _skrot_naglowka(xml: bytes) -> str:
    return base64.b64encode(hashlib.sha256(xml).digest()).decode()


def _dowod_skrotu(cfg, nr_ksef: str, bajty: bytes) -> Path:
    """Miejsce dowodu bajtów o niezgodnym skrócie: nazwa niesie skrót tych bajtów."""
    skrot = hashlib.sha256(bajty).hexdigest()[:16]
    return cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / "skrot-niezgodny" / f"{nr_ksef}-{skrot}.xml"


def _klient_faktur(
    faktury: list[dict], hwm: str, pobrania: dict[str, tuple[bytes, str]], pobrane: list[str]
) -> httpx.Client:
    """Metadane `faktury` i GET XML per numer KSeF z `pobrania` (bajty, nagłówek `x-ms-meta-hash`).
    Wpis w `pobrania` można podmienić między pullami; `pobrane` zbiera numery, których XML pobrano."""

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": hwm, "invoices": faktury},
            )
        for nr_ksef, (xml, naglowek) in pobrania.items():
            if request.url.path.endswith(f"/invoices/ksef/{nr_ksef}"):
                pobrane.append(nr_ksef)
                return httpx.Response(
                    200, content=xml, headers={"content-type": "application/xml", "x-ms-meta-hash": naglowek}
                )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def _zasiej_wiersz_ze_zlym_skrotem(cfg, meta: dict, xml_na_dysku: bytes, xml_z_naglowkiem: bytes) -> Path:
    """Wiersz w stanie sprzed poprawki: bajty `xml_na_dysku` pod `koszty/`, nagłówek KSeF odpowiada
    `xml_z_naglowkiem`, więc `hash_sha256_zgodny = 0` i kwarantanna."""
    sciezka = cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / f"{meta['ksefNumber']}.xml"
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(xml_na_dysku)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        with transakcja(conn):
            ksef_pull._wstaw_fakture(
                conn, meta, cfg.firma_nip, sciezka, xml_na_dysku, _skrot_naglowka(xml_z_naglowkiem),
                "blad", ["skrót SHA-256 pobranego XML nie zgadza się z nagłówkiem KSeF"], None, None, None,
            )
    finally:
        conn.close()
    return sciezka


def test_pull_niezgodny_skrot_nie_wstawia_faktury_zostawia_dowod_i_stoi_punkt(cfg):
    """Niezgodny skrót z nagłówkiem KSeF: faktura nie trafia do bazy ani do kwarantanny XSD. Bajty zostają
    na dysku jako dowód obok `koszty/`, faktura jest na liście `skrot_niezgodny` z powodem, a punkt ciągłości
    stoi przed datą trwałego zapisu (HWM 2026-08-10 by go przesunął)."""
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    pobrane: list[str] = []
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_bytes, SKROT_OBCY)}, pobrane)

    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert wynik.nowe == []
    assert wynik.kwarantanna == []
    assert len(wynik.skrot_niezgodny) == 1
    opis = wynik.skrot_niezgodny[0]
    assert KSEF_ZAKUPU in opis
    assert "skrót nie zgadza się z KSeF" in opis
    assert "następne pobranie spróbuje ponownie" in opis
    assert not wynik.bez_zmian
    assert _dowod_skrotu(cfg, KSEF_ZAKUPU, xml_bytes).read_bytes() == xml_bytes
    assert not (cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / f"{KSEF_ZAKUPU}.xml").exists()

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0
        assert conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_pull_skrot_niezgodny'"
        ).fetchone()[0] == 1
        punkt = conn.execute(
            "SELECT ostatnia_data_do FROM ksef_stan_pobierania WHERE srodowisko = 'test'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert punkt == "2026-08-02T00:00:00+00:00"


def test_pull_ponowne_pobranie_ze_zgodnym_skrotem_wstawia_fakture_jako_ok(cfg):
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    pobrania = {KSEF_ZAKUPU: (xml_bytes, SKROT_OBCY)}
    pobrane: list[str] = []
    _pull(cfg, srodowisko="test", client=_klient_faktur([meta], HWM_PIERWSZY, pobrania, pobrane))
    pobrania[KSEF_ZAKUPU] = (xml_bytes, _skrot_naglowka(xml_bytes))

    wynik = _pull(cfg, srodowisko="test", client=_klient_faktur([meta], HWM_PIERWSZY, pobrania, pobrane))

    assert wynik.nowe == [KSEF_ZAKUPU]
    assert wynik.kwarantanna == []
    assert wynik.skrot_niezgodny == []
    assert pobrane == [KSEF_ZAKUPU, KSEF_ZAKUPU]
    sciezka = cfg.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / f"{KSEF_ZAKUPU}.xml"
    assert sciezka.read_bytes() == xml_bytes
    assert _dowod_skrotu(cfg, KSEF_ZAKUPU, xml_bytes).read_bytes() == xml_bytes

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT status_walidacji_xsd, hash_sha256_zgodny FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchall()
        ile_dokumentow = conn.execute(
            "SELECT count(*) FROM dokument WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
        punkt = conn.execute(
            "SELECT ostatnia_data_do FROM ksef_stan_pobierania WHERE srodowisko = 'test'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("ok", 1)]
    assert ile_dokumentow == 1
    assert punkt == HWM_PIERWSZY


def test_pull_druga_zgodna_faktura_z_tego_pobrania_wchodzi_raz(cfg):
    xml_a = _fa3_xml("1111111111", "FV/1/08/2026")
    meta_a = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    nr_b = "2222222222-20260801-010080615740-B2"
    xml_b = _fa3_xml("2222222222", "FV/2/08/2026")
    meta_b = _meta(nr_b, "FV/2/08/2026", "2222222222", "2026-08-03T00:00:00+00:00")
    faktury = [meta_a, meta_b]
    pobrania = {KSEF_ZAKUPU: (xml_a, SKROT_OBCY), nr_b: (xml_b, _skrot_naglowka(xml_b))}
    pobrane: list[str] = []

    wynik1 = _pull(cfg, srodowisko="test", client=_klient_faktur(faktury, HWM_PIERWSZY, pobrania, pobrane))
    assert wynik1.nowe == [nr_b]
    assert [opis.split(":")[0] for opis in wynik1.skrot_niezgodny] == [KSEF_ZAKUPU]

    pobrania[KSEF_ZAKUPU] = (xml_a, _skrot_naglowka(xml_a))
    wynik2 = _pull(cfg, srodowisko="test", client=_klient_faktur(faktury, HWM_PIERWSZY, pobrania, pobrane))

    assert wynik2.nowe == [KSEF_ZAKUPU]
    assert wynik2.juz_znane_pominiete == 1
    assert pobrane.count(nr_b) == 1
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (nr_b,)).fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM dokument WHERE nr_ksef = ?", (nr_b,)).fetchone()[0] == 1
    finally:
        conn.close()


def test_pull_naprawia_wiersz_z_niezgodnym_skrotem_gdy_zgodne_bajty_przyjda(cfg):
    """Wiersz wpisany przed poprawką (`hash_sha256_zgodny = 0`) naprawia się przy pobraniu: KSeF podaje
    zgodny skrót, więc bajty w `koszty/` zastępują się nowymi, a poprzednie zostają jako dowód.
    Wiersz i dokument w rejestrze dostają skrót nowych bajtów."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    sciezka = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    pobrane: list[str] = []
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, pobrane)

    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert wynik.naprawione == [KSEF_ZAKUPU]
    assert wynik.nowe == []
    assert wynik.kwarantanna == []
    assert wynik.skrot_niezgodny == []
    assert pobrane == [KSEF_ZAKUPU]
    assert sciezka.read_bytes() == xml_zgodny
    assert _dowod_skrotu(cfg, KSEF_ZAKUPU, xml_stary).read_bytes() == xml_stary

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT status_walidacji_xsd, hash_sha256_ksef, hash_sha256_zgodny FROM faktura_zakupu WHERE nr_ksef = ?",
            (KSEF_ZAKUPU,),
        ).fetchone()
        dokument = conn.execute(
            "SELECT hash_sha256, rozmiar_bajtow FROM dokument WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()
        ile_naprawien = conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_pull_naprawa_skrotu'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert (wiersz["status_walidacji_xsd"], wiersz["hash_sha256_ksef"], wiersz["hash_sha256_zgodny"]) == (
        "ok", _skrot_naglowka(xml_zgodny), 1,
    )
    assert (dokument["hash_sha256"], dokument["rozmiar_bajtow"]) == (_skrot_naglowka(xml_zgodny), len(xml_zgodny))
    assert ile_naprawien == 1


def test_pull_zaksiegowany_wiersz_z_niezgodnym_skrotem_zostaje_bez_zmian(cfg):
    """Zaksięgowana faktura nie dostaje podmienionych bajtów, nawet gdy KSeF podaje zgodny skrót: bajty nie
    są pobierane ponownie, a wiersz i dokument zostają jak były."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    sciezka = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE nr_ksef = ?", (KSEF_ZAKUPU,))
        conn.commit()
    finally:
        conn.close()
    pobrane: list[str] = []
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, pobrane)

    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert wynik.naprawione == []
    assert len(wynik.skrot_niezgodny) == 1
    assert "zaksięgowana" in wynik.skrot_niezgodny[0]
    assert pobrane == []
    assert sciezka.read_bytes() == xml_stary
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        zgodny = conn.execute(
            "SELECT hash_sha256_zgodny FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
        hash_dokumentu = conn.execute(
            "SELECT hash_sha256 FROM dokument WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert zgodny == 0
    assert hash_dokumentu == _skrot_naglowka(xml_stary)


def test_pull_faktura_zaksiegowana_w_trakcie_pobierania_nie_dostaje_nowych_bajtow(cfg, monkeypatch):
    """Straż „zaksięgowana” stoi przed pobraniem, ale faktura może zaksięgować się w trakcie GET XML. Wtedy przed
    UPDATE trzeba sprawdzić ją ponownie: wiersz i plik zostają bez zmian, a skrót idzie do skrot_niezgodny.

    Ręcznie: wiersz ma stary XML z niezgodnym skrótem, GET zwraca zgodny XML, a sam GET ustawia status_ksiegowania.
    Bez ponownej straży UPDATE podmieniłby bajty i ustawiłby hash_sha256_zgodny = 1."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    sciezka = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    pobrane: list[str] = []
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, pobrane)
    pobieranie_oryginalne = ksef_pull._pobierz_fakture_xml

    def pobierz_i_zaksieguj(http, base_url, sesja, nr_ksef, conn):
        wynik = pobieranie_oryginalne(http, base_url, sesja, nr_ksef, conn)
        conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE nr_ksef = ?", (nr_ksef,))
        return wynik

    monkeypatch.setattr(ksef_pull, "_pobierz_fakture_xml", pobierz_i_zaksieguj)
    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert pobrane == [KSEF_ZAKUPU]
    assert wynik.naprawione == []
    assert len(wynik.skrot_niezgodny) == 1
    assert "zaksięgowana" in wynik.skrot_niezgodny[0]
    assert sciezka.read_bytes() == xml_stary
    assert not _dowod_skrotu(cfg, KSEF_ZAKUPU, xml_stary).exists()
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        zgodny = conn.execute(
            "SELECT hash_sha256_zgodny FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
        hash_dokumentu = conn.execute(
            "SELECT hash_sha256 FROM dokument WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert zgodny == 0
    assert hash_dokumentu == _skrot_naglowka(xml_stary)


def test_pull_naprawa_z_nieudanym_zapisem_pliku_zostaje_w_kolejce(cfg, monkeypatch):
    """Plik XML nie trafia na dysk po commicie naprawy: pobranie nie pada. Wiersz i wpis dziennika zostają w bazie,
    wiersz trafia do `naprawione`, a w `naprawa_bledy` jest informacja, że plik czeka w kolejce."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    sciezka_xml = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, [])

    oryginalny_zapis = plik_wyniku.zapisz_atomowo

    def zapis_nieudany_dla_xml(sciezka, bajty):
        # CSV na końcu pobierania idzie tą samą funkcją; ten test dotyczy tylko naprawy XML, więc CSV przechodzi.
        if sciezka.suffix == ".xml":
            raise OSError("dysk jest zablokowany")
        oryginalny_zapis(sciezka, bajty)

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", zapis_nieudany_dla_xml)
    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert wynik.naprawione == [KSEF_ZAKUPU]
    assert len(wynik.naprawa_bledy) == 1
    assert KSEF_ZAKUPU in wynik.naprawa_bledy[0]
    assert "plik czeka" in wynik.naprawa_bledy[0]
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        zgodny = conn.execute(
            "SELECT hash_sha256_zgodny FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
        kolejka = [w[0] for w in conn.execute("SELECT sciezka FROM plik_oczekujacy ORDER BY id").fetchall()]
    finally:
        conn.close()
    assert zgodny == 1
    # Dwa osobne pliki: dowód starych bajtów w `skrot-niezgodny/` i naprawiony XML. Każdy ma własną ścieżkę, więc
    # wiersze się nie łączą. Zapis dowodu pada pierwszy i przerywa resztę zapisów po commicie, ale wiersze zostają.
    assert len(kolejka) == 2
    assert sum("skrot-niezgodny" in s for s in kolejka) == 1
    assert str(sciezka_xml) in kolejka


def test_otwarcie_bazy_dopisuje_plik_naprawy_czekajacy_w_kolejce(cfg, monkeypatch):
    """Po nieudanym zapisie pliku naprawy otwarcie bazy zapisuje plik z kolejki samo, bez polecenia `plik ponow`."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    sciezka = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    klient = _klient_faktur([meta], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, [])

    oryginalny_zapis = plik_wyniku.zapisz_atomowo

    def zapis_nieudany_dla_xml(sciezka, bajty):
        # CSV na końcu pobierania idzie tą samą funkcją; ten test dotyczy tylko naprawy XML, więc CSV przechodzi.
        if sciezka.suffix == ".xml":
            raise OSError("dysk jest zablokowany")
        oryginalny_zapis(sciezka, bajty)

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", zapis_nieudany_dla_xml)
    _pull(cfg, srodowisko="test", client=klient)
    monkeypatch.undo()
    assert sciezka.read_bytes() == xml_stary

    klienci_sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    assert sciezka.read_bytes() == xml_zgodny
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        oczekujacych = conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0]
    finally:
        conn.close()
    assert oczekujacych == 0


KSEF_NAPRAWA_BLAD = "1111111111-20260801-010080615741-B1"
KSEF_NAPRAWA_OK = "1111111111-20260801-010080615742-B2"
KSEF_NOWA = "1111111111-20260803-010080615743-C3"


def test_blad_jednego_wiersza_naprawy_nie_przerywa_pobierania_nowych_faktur(cfg):
    """Dwa wiersze z niezgodnym skrótem do naprawy i jedna nowa faktura w tym samym pullu. KSeF odpowiada 500
    na pobranie pierwszego wiersza. Dawniej ten wyjątek przerywał cały pull, więc nowa faktura nie trafiała do
    bazy. Teraz błąd idzie do `naprawa_bledy` z numerem i powódem, wiersz zostaje bez zmian, drugi wiersz się
    naprawia, a nowa faktura się pobiera.

    Ręcznie: pobrania w kolejności B1 (500), B2 (zgodny), C3 (nowa): 3 GET-y, 1 błąd, 1 naprawa, 1 nowa."""
    xml_stary_b1 = _fa3_xml("1111111111", "FV/1/08/B1 stara")
    xml_zgodny_b1 = _fa3_xml("1111111111", "FV/1/08/B1")
    xml_stary_b2 = _fa3_xml("1111111111", "FV/1/08/B2 stara")
    xml_zgodny_b2 = _fa3_xml("1111111111", "FV/1/08/B2")
    xml_nowa = _fa3_xml("1111111111", "FV/1/09/C3")
    meta_b1 = _meta(KSEF_NAPRAWA_BLAD, "FV/1/08/B1", "1111111111", "2026-08-02T00:00:00+00:00")
    meta_b2 = _meta(KSEF_NAPRAWA_OK, "FV/1/08/B2", "1111111111", "2026-08-02T00:00:00+00:00")
    meta_nowa = _meta(KSEF_NOWA, "FV/1/09/C3", "1111111111", "2026-08-03T00:00:00+00:00")
    sciezka_b1 = _zasiej_wiersz_ze_zlym_skrotem(cfg, meta_b1, xml_stary_b1, xml_zgodny_b1)
    _zasiej_wiersz_ze_zlym_skrotem(cfg, meta_b2, xml_stary_b2, xml_zgodny_b2)
    pobrane: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": HWM_PIERWSZY,
                      "invoices": [meta_nowa]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{KSEF_NAPRAWA_BLAD}"):
            pobrane.append(KSEF_NAPRAWA_BLAD)
            return httpx.Response(500, text="chwilowy błąd KSeF")
        for nr_ksef, xml in ((KSEF_NAPRAWA_OK, xml_zgodny_b2), (KSEF_NOWA, xml_nowa)):
            if request.url.path.endswith(f"/invoices/ksef/{nr_ksef}"):
                pobrane.append(nr_ksef)
                return httpx.Response(
                    200, content=xml,
                    headers={"content-type": "application/xml", "x-ms-meta-hash": _skrot_naglowka(xml)},
                )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        wynik = _pull(cfg, srodowisko="test", client=klient)

    assert len(wynik.naprawa_bledy) == 1
    assert KSEF_NAPRAWA_BLAD in wynik.naprawa_bledy[0] and "500" in wynik.naprawa_bledy[0]
    assert wynik.naprawione == [KSEF_NAPRAWA_OK]
    assert wynik.nowe == [KSEF_NOWA]
    assert pobrane == [KSEF_NAPRAWA_BLAD, KSEF_NAPRAWA_OK, KSEF_NOWA]
    assert sciezka_b1.read_bytes() == xml_stary_b1, "wiersz z błędem zostaje bez zmian"

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    try:
        wiersze = {
            r["nr_ksef"]: r
            for r in conn.execute(
                "SELECT nr_ksef, hash_sha256_zgodny, data_wykonania FROM faktura_zakupu"
            ).fetchall()
        }
        ile_bledow = conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_pull_naprawa_blad'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert wiersze[KSEF_NAPRAWA_BLAD]["hash_sha256_zgodny"] == 0
    assert wiersze[KSEF_NAPRAWA_OK]["hash_sha256_zgodny"] == 1
    assert KSEF_NOWA in wiersze
    assert ile_bledow == 1


def test_naprawa_przelicza_date_wykonania_z_nowych_bajtow(cfg):
    """Wiersz sprzed poprawki nie ma `data_wykonania` (wpisany bez P_6). Zgodny XML z KSeF ma P_6 = 2026-07-30, więc po
    naprawie wiersz niesie tę datę. Data nie zostaje po starych bajtach. Liczby: P_6 = 30 lipca, wystawienie 1 sierpnia."""
    xml_stary = _fa3_xml("1111111111", "FV/1/08/2026 stara")
    xml_zgodny = _fa3_xml("1111111111", "FV/1/08/2026").replace(
        b"<P_13_1>", b"<P_6>2026-07-30</P_6><P_13_1>", 1
    )
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    _zasiej_wiersz_ze_zlym_skrotem(cfg, meta, xml_stary, xml_zgodny)
    klient = _klient_faktur([], HWM_PIERWSZY, {KSEF_ZAKUPU: (xml_zgodny, _skrot_naglowka(xml_zgodny))}, [])

    wynik = _pull(cfg, srodowisko="test", client=klient)

    assert wynik.naprawione == [KSEF_ZAKUPU]
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        data_wykonania = conn.execute(
            "SELECT data_wykonania FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert data_wykonania == "2026-07-30"


def test_punkt_ciaglosci_nie_idzie_gdy_pobranie_w_oknie_padnie(cfg):
    """R105#4: pobranie XML drugiej faktury w oknie pada na 500. Punkt ciągłości zostaje na poprzedniej wartości,
    pierwsza faktura zostaje zapisana, a następny pull dociąga drugą i nie dubluje pierwszej."""
    xml_a = _fa3_xml("1111111111", "FV/1/08/2026")
    meta_a = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    xml_b = _fa3_xml("2222222222", "FV/2/08/2026")
    meta_b = _meta("2222222222-20260801-010080615740-B2", "FV/2/08/2026", "2222222222", "2026-08-02T00:00:00+00:00")
    stan: dict = {"hwm": "2026-08-05T00:00:00+00:00", "faktury": [], "b_pada": True}

    def z_naglowkiem(xml: bytes) -> httpx.Response:
        skrot = base64.b64encode(hashlib.sha256(xml).digest()).decode()
        return httpx.Response(200, content=xml, headers={"content-type": "application/xml", "x-ms-meta-hash": skrot})

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": stan["hwm"], "invoices": stan["faktury"]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta_a['ksefNumber']}"):
            return z_naglowkiem(xml_a)
        if request.url.path.endswith(f"/invoices/ksef/{meta_b['ksefNumber']}"):
            if stan["b_pada"]:
                return httpx.Response(500, json={"status": {"code": 500, "description": "awaria"}})
            return z_naglowkiem(xml_b)
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    _pull(cfg, srodowisko="test", client=client)  # punkt 2026-08-05, bez faktur

    stan["faktury"] = [meta_a, meta_b]
    stan["hwm"] = "2026-08-10T00:00:00+00:00"
    with pytest.raises(KsefError):
        _pull(cfg, srodowisko="test", client=client)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert ksef_pull._pobierz_stan(conn, "test") == datetime(2026, 8, 5, tzinfo=timezone.utc)
        assert conn.execute("SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (meta_a["ksefNumber"],)).fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (meta_b["ksefNumber"],)).fetchone()[0] == 0
    finally:
        conn.close()

    stan["b_pada"] = False
    wynik = _pull(cfg, srodowisko="test", client=client)
    assert wynik.nowe == [meta_b["ksefNumber"]]
    assert wynik.juz_znane_pominiete == 1
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert ksef_pull._pobierz_stan(conn, "test") == datetime(2026, 8, 10, tzinfo=timezone.utc)
    finally:
        conn.close()


def test_pull_zapisuje_i_wznawia_od_punktu_ciaglosci(cfg):
    """Drugi pull startuje od `permanentStorageHwmDate` zapisanego przy
    pierwszym, nie od `data_rozpoczecia` z configu."""
    okna_od: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            import json

            body = json.loads(request.content)
            okna_od.append(body["dateRange"]["from"])
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2026-08-10T00:00:00+00:00", "invoices": []},
            )
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    _pull(cfg, srodowisko="test", client=client)
    _pull(cfg, srodowisko="test", client=client)

    assert len(okna_od) == 2
    assert okna_od[0].startswith("2026-07-14")  # data_rozpoczecia z configu
    assert okna_od[1].startswith("2026-08-10")  # HWM zapisany po pierwszym pull-u


def test_punkt_ciaglosci_nie_wybiega_poza_okno_gdy_kolejne_okno_padnie(cfg):
    """HWM z KSeF opisuje stan całego systemu i jest późniejszy niż okno. Gdy drugie okno
    się nie uda, zapisany punkt ma być końcem PIERWSZEGO okna, nie HWM: inaczej następny pull
    zacząłby po fakturach z przerwy i ich był nie pobrał."""
    zakresy: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            import json

            zakresy.append(json.loads(request.content)["dateRange"])
            if len(zakresy) == 1:
                return httpx.Response(
                    200,
                    json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2099-01-01T00:00:00+00:00", "invoices": []},
                )
            return httpx.Response(500, json={"status": {"code": 500, "description": "awaria"}})
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    # Zegar tego testu stoi na 2026-08-26 (autouse), więc od 2026-07-14 wypada jedno okno.
    # Start od 2026-05-01 daje dwa okna: 85 dni i reszta.
    with pytest.raises(KsefError):
        _pull(cfg, srodowisko="test", client=client, od_daty=date(2026, 5, 1))
    assert len(zakresy) == 2, "test wymaga co najmniej dwóch okien (start 2026-07-14, limit 85 dni)"

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        punkt = ksef_pull._pobierz_stan(conn, "test")
    finally:
        conn.close()
    assert punkt == datetime.fromisoformat(zakresy[0]["to"])

def test_pull_scala_faktury_z_wielu_stron_odpowiedzi(cfg):
    """`hasMore` przy zapytaniu o metadane: KSeF potrafi zwrócić więcej
    faktur niż mieści jedna strona (`_STRONA_ROZMIAR`). Pull musi przejść
    WSZYSTKIE strony jednego okna, nie tylko pierwszą — inaczej faktura
    widoczna dopiero na drugiej stronie zostałaby po cichu pominięta w
    tym przebiegu (i to bez błędu — `wynik.nowe` po prostu byłby krótszy,
    niż powinien)."""
    xml_a = _fa3_xml("1111111111", "FV/A/08/2026")
    meta_a = _meta("1111111111-20260801-010080615740-A1", "FV/A/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    xml_b = _fa3_xml("2222222222", "FV/B/08/2026")
    meta_b = _meta("2222222222-20260801-010080615740-B2", "FV/B/08/2026", "2222222222", "2026-08-03T00:00:00+00:00")

    oglądane_offsety: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            offset = int(request.url.params["pageOffset"])
            oglądane_offsety.append(offset)
            if offset == 0:
                # Strona 1: jedna faktura, `hasMore=True` — jest jeszcze
                # druga strona do pobrania w TYM SAMYM oknie.
                return httpx.Response(
                    200,
                    json={
                        "hasMore": True,
                        "isTruncated": False,
                        "permanentStorageHwmDate": "2026-08-02T00:00:00+00:00",
                        "invoices": [meta_a],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "hasMore": False,
                    "isTruncated": False,
                    "permanentStorageHwmDate": "2026-08-03T00:00:00+00:00",
                    "invoices": [meta_b],
                },
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta_a['ksefNumber']}"):
            return httpx.Response(200, content=xml_a, headers={"content-type": "application/xml"})
        if request.url.path.endswith(f"/invoices/ksef/{meta_b['ksefNumber']}"):
            return httpx.Response(200, content=xml_b, headers={"content-type": "application/xml"})
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    wynik = _pull(cfg, srodowisko="test", client=client)

    assert oglądane_offsety == [0, 1], "druga strona nie została w ogóle poproszona"
    assert sorted(wynik.nowe) == sorted([meta_a["ksefNumber"], meta_b["ksefNumber"]])
    assert wynik.kwarantanna == []

    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    zapisane = conn.execute(
        "SELECT nr_ksef FROM faktura_zakupu ORDER BY nr_ksef"
    ).fetchall()
    conn.close()
    assert {w["nr_ksef"] for w in zapisane} == {meta_a["ksefNumber"], meta_b["ksefNumber"]}

    # Punkt ciągłości na następny pull to HWM z OSTATNIEJ strony
    # (`hasMore=False`), nie z pierwszej — inaczej kolejny pull cofnąłby
    # się i pobierał drugą stronę od nowa.
    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    stan = conn.execute(
        "SELECT ostatnia_data_do FROM ksef_stan_pobierania WHERE srodowisko = 'test'"
    ).fetchone()
    conn.close()
    assert stan["ostatnia_data_do"].startswith("2026-08-03")


def test_pull_od_daty_pozniejszy_niz_punkt_ciaglosci_nie_przesuwa_go(cfg):
    """C104#3. Zapisany punkt to 2026-08-10 (HWM pierwszego pobrania). Ręczny start 2026-08-20 jest
    późniejszy: okno go nie obejmuje (10.08 do 20.08), więc punkt zostaje na 10.08 i kolejne zwykłe
    pobranie pobierze tę lukę. Zegar testu stoi na 2026-08-26; bez poprawki punkt wynosiłby 2026-08-26."""
    zapytane_od: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            import json

            zapytane_od.append(json.loads(request.content)["dateRange"]["from"])
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2026-08-10T00:00:00+00:00", "invoices": []},
            )
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    _pull(cfg, srodowisko="test", client=client)
    _pull(cfg, srodowisko="test", od_daty=date(2026, 8, 20), client=client)

    assert zapytane_od[1].startswith("2026-08-20")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        punkt = ksef_pull._pobierz_stan(conn, "test")
    finally:
        conn.close()
    assert punkt == datetime(2026, 8, 10, tzinfo=timezone.utc)


def test_pull_od_daty_wczesniejszy_niz_punkt_cofa_okno(cfg):
    """R105#3. Zapisany punkt to 2026-08-10 (HWM pierwszego pobrania). Ręczny `od_daty` 2026-08-01 cofa okno: zapytanie
    zaczyna się 1.08, a punkt zostaje na 10.08, bo HWM z KSeF go nie przesuwa. Zegar testu stoi na 2026-08-26."""
    zapytane_od: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            import json

            zapytane_od.append(json.loads(request.content)["dateRange"]["from"])
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2026-08-10T00:00:00+00:00", "invoices": []},
            )
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    _pull(cfg, srodowisko="test", client=client)
    _pull(cfg, srodowisko="test", od_daty=date(2026, 8, 1), client=client)

    assert zapytane_od[1].startswith("2026-08-01")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        punkt = ksef_pull._pobierz_stan(conn, "test")
    finally:
        conn.close()
    assert punkt == datetime(2026, 8, 10, tzinfo=timezone.utc)


def test_eksport_csv_ma_sciezke_wzgledna_nie_dyskowa(cfg):
    r"""CSV idzie do gita, więc `sciezka_xml` nie może nieść układu dysku.

    Regresja: `dane/eksport/faktury-zakup.csv` był jedynym
    z pięciu eksportów, który zawierał ścieżkę bezwzględną
. Docstring
    `eksportuj_csv` obiecywał zrzut deterministyczny, a ta jedna kolumna
    tę obietnicę łamała: ten sam stan bazy dawał na innej maszynie inny
    plik. W BAZIE ścieżka bezwzględna zostaje — `faktury.odtworz` po niej
    czyta — więc test pilnuje granicy: baza bezwzględna, eksport względny.
    """
    conn = db.polacz(cfg.sciezka("baza_danych"))
    # Te testy nie wołają `pull`, a to on zwykle stawia schemat.
    db.migruj(conn)
    sciezka_bezwzgledna = (
        cfg.sciezka("biezace") / "2026" / "koszty" / "TEST-1.xml"
    )
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
             data_trwalego_zapisu,
             netto, vat, brutto, waluta, status_walidacji_xsd,
             status_ksiegowania, sciezka_xml)
        VALUES ('TEST-1', 'FV/1', '1122003069', 'Dostawca',
                '2026-08-01', '2026-08-01T09:00:00Z',
                '2026-08-01T10:00:00Z', '2026-08-01T10:00:01Z',
                '100.00', '23.00', '123.00', 'PLN', 'ok',
                'niezaksiegowana', ?)
        """,
        (str(sciezka_bezwzgledna),),
    )
    conn.commit()

    sciezka_csv = _eksportuj_csv(cfg, conn)
    conn.close()

    tresc = sciezka_csv.read_text(encoding="utf-8")
    assert "20_BIEZACE/2026/koszty/TEST-1.xml" in tresc
    assert str(cfg.katalog_glowny) not in tresc, (
        "eksport wyniósł do gita katalog główny tej maszyny"
    )


def test_eksport_csv_zostawia_sciezke_spoza_katalogu_glownego(cfg, tmp_path):
    """Plik spoza drzewa projektu nie wywraca całego zrzutu.

    `relative_to` rzuca wtedy `ValueError`. Wybór jest świadomy: taka
    faktura ma być WIDOCZNA w eksporcie ze swoją prawdziwą ścieżką, a nie
    przemilczana ani zamieniona w wyjątek, który zabiera pozostałe
    wiersze."""
    # NAPRAWDĘ poza katalogiem głównym: `cfg` stoi na `tmp_path`, więc
    # `tmp_path / cokolwiek` byłoby wewnątrz drzewa i test niczego by
    # nie dowiódł — sprawdzałby gałąź `relative_to`, nie fallback.
    obca = tmp_path.parent / f"poza-{tmp_path.name}" / "OBCA-1.xml"
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
             data_trwalego_zapisu,
             netto, vat, brutto, waluta, status_walidacji_xsd,
             status_ksiegowania, sciezka_xml)
        VALUES ('OBCA-1', 'FV/2', '1122003069', 'Dostawca',
                '2026-08-01', '2026-08-01T09:00:00Z',
                '2026-08-01T10:00:00Z', '2026-08-01T10:00:02Z',
                '100.00', '23.00', '123.00', 'PLN', 'ok',
                'niezaksiegowana', ?)
        """,
        (str(obca),),
    )
    conn.commit()

    sciezka_csv = _eksportuj_csv(cfg, conn)
    conn.close()

    assert str(obca) in sciezka_csv.read_text(encoding="utf-8")


def test_eksport_csv_dziala_przy_wzglednym_katalogu_glownym(tmp_path, monkeypatch):
    r"""Korzeń podany względnie (`config.wczytaj(Path(".."))`) też ma dać
    ścieżkę względną w CSV.

    Regresja złapana dopiero na prawdziwym uruchomieniu:
    `cfg.katalog_glowny` był wtedy dosłownym `..`, `relative_to` nie
    dopasowało absolutnej ścieżki z bazy, fallback zwrócił pełne
    `E:\...` i CSV wyszedł taki sam jak przed poprawką. Pozostałe testy
    tego nie widzą, bo `tmp_path` jest zawsze absolutny — dlatego ten
    jeden świadomie wchodzi do katalogu przez ścieżkę względną."""
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    monkeypatch.chdir(tmp_path / "..")
    cfg_wzgledny = config.wczytaj(Path(tmp_path.name))

    conn = db.polacz(cfg_wzgledny.sciezka("baza_danych"))
    db.migruj(conn)
    sciezka = cfg_wzgledny.sciezka("biezace") / "2026" / "koszty" / "WZGL-1.xml"
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
             data_trwalego_zapisu,
             netto, vat, brutto, waluta, status_walidacji_xsd,
             status_ksiegowania, sciezka_xml)
        VALUES ('WZGL-1', 'FV/3', '1122003069', 'Dostawca',
                '2026-08-01', '2026-08-01T09:00:00Z',
                '2026-08-01T10:00:00Z', '2026-08-01T10:00:03Z',
                '100.00', '23.00', '123.00', 'PLN', 'ok',
                'niezaksiegowana', ?)
        """,
        (str(sciezka.resolve()),),
    )
    conn.commit()

    sciezka_csv = _eksportuj_csv(cfg_wzgledny, conn)
    conn.close()

    tresc = sciezka_csv.read_text(encoding="utf-8")
    assert "20_BIEZACE/2026/koszty/WZGL-1.xml" in tresc
    assert str(tmp_path.resolve()) not in tresc


KSEF_ZAKUPU = "1111111111-20260801-010080615740-A1"


def test_udane_pobranie_zapisuje_nazwy_ktore_czyta_pulpit(cfg):
    """Kontrakt nazw między pobraniem a pulpitem: `uslugi.harmonogram` czyta z dziennika
    `ksef_pull_start` i `ksef_pull_koniec`, które zapisuje prawdziwe `pull`. Zmiana nazwy po stronie
    pobrania nie może przejść przy zielonych testach: wtedy pulpit milczy o świeżym pobraniu
    albo mówi NIGDY, mimo że faktury wpadły do bazy."""
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta("1111111111-20260801-010080615740-A1", "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": "2026-08-02T00:00:00+00:00", "invoices": [meta]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta['ksefNumber']}"):
            hash_b64 = base64.b64encode(hashlib.sha256(xml_bytes).digest()).decode()
            return httpx.Response(
                200, content=xml_bytes, headers={"content-type": "application/xml", "x-ms-meta-hash": hash_b64}
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    _pull(cfg, srodowisko="test", client=httpx.Client(transport=httpx.MockTransport(handler)))

    # Dziennik ma czas z bazy (`strftime('now')`), więc pulpit pyta o prawdziwy zegar.
    teraz = datetime.now(timezone.utc)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        stan = harmonogram.stan_automatu(
            conn, teraz=teraz, nazwa_zadania_podmiotu="", zapytaj_system=lambda: None
        )
        assert stan.ostatni_start_pulla is not None
        assert stan.ostatni_udany_pull is not None
        assert stan.przerwany is False
        assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=teraz) is None
    finally:
        conn.close()


def test_pobranie_padniete_po_starcie_pokazuje_sie_na_pulpicie_jako_przerwane(cfg):
    """Metadane padają po `ksef_pull_start`: pobranie kończy się wyjątkiem i nie zapisuje `ksef_pull_koniec`.
    Pulpit ma to nazwać przerwaniem w trakcie, a nie NIGDY ani brakiem pobrań od progu."""

    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(500, text="awaria KSeF")
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    with pytest.raises(KsefError):
        _pull(cfg, srodowisko="test", client=httpx.Client(transport=httpx.MockTransport(handler)))

    # Start zapisał się przed chwilą; przesunięcie o 31 min odtwarza pobranie, które już nie trwa.
    teraz = datetime.now(timezone.utc) + timedelta(minutes=31)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        stan = harmonogram.stan_automatu(
            conn, teraz=teraz, nazwa_zadania_podmiotu="", zapytaj_system=lambda: None
        )
        assert stan.ostatni_start_pulla is not None
        assert stan.ostatni_udany_pull is None
        assert stan.przerwany is True
        assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=teraz) == (
            "Pobieranie faktur z KSeF przerwało się w trakcie — uruchom "
            "`ksef pull` i sprawdź, na czym staje."
        )
    finally:
        conn.close()


def _klient_z_faktura(xml_bytes: bytes, meta: dict, hwm: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        odp = _auth_handlers(request)
        if odp is not None:
            return odp
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={"hasMore": False, "isTruncated": False, "permanentStorageHwmDate": hwm, "invoices": [meta]},
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta['ksefNumber']}"):
            hash_b64 = base64.b64encode(hashlib.sha256(xml_bytes).digest()).decode()
            return httpx.Response(
                200, content=xml_bytes, headers={"content-type": "application/xml", "x-ms-meta-hash": hash_b64}
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def _zarejestruj_recznie(cfg, xml_bytes: bytes, kontekst) -> int:
    plik = cfg.katalog_glowny / "reczne" / "faktura.xml"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(xml_bytes)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        oznacz_podmiot(conn)
        return uslugi_dokumenty.zarejestruj_plik(conn, plik, rodzaj="faktura_zakupu", kontekst=kontekst).dokument_id
    finally:
        conn.close()


def test_pull_wiaze_plik_zarejestrowany_recznie_bez_drugiego_wiersza(cfg, kontekst):
    """Ręczna rejestracja tych samych bajtów (bez numeru KSeF) nie może wywracać pobierania: pull
    dopisuje numer KSeF do istniejącego dokumentu i wiąże go z nowo wstawioną fakturą zakupu."""
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    dokument_id = _zarejestruj_recznie(cfg, xml_bytes, kontekst)

    wynik = _pull(cfg, srodowisko="test", client=_klient_z_faktura(xml_bytes, meta, "2026-08-02T00:00:00+00:00"))

    assert wynik.nowe == [KSEF_ZAKUPU]
    assert wynik.konflikty_rejestru == []
    conn = db.polacz(cfg.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    try:
        faktura = conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)).fetchone()
        assert faktura is not None
        ile_wierszy = conn.execute(
            "SELECT count(*) FROM dokument WHERE hash_sha256 = ?",
            (dokumenty_model.skrot(xml_bytes),),
        ).fetchone()[0]
        assert ile_wierszy == 1
        dokument = dokumenty_model.po_id(conn, dokument_id)
        assert dokument is not None
        assert (dokument.nr_ksef, dokument.encja_typ, dokument.encja_id) == (
            KSEF_ZAKUPU,
            "faktura_zakupu",
            faktura["id"],
        )
    finally:
        conn.close()


def test_pull_nie_wstawia_faktury_gdy_plik_powiazany_z_inna_encja(cfg, kontekst):
    """Plik już powiązany z inną encją to ta sama faktura w rejestrze: pull nie wstawia drugiej faktury
    zakupu, zgłasza konflikt i nie przesuwa punktu ciągłości za jej datę utrwalenia (2026-08-02), choć
    KSeF podaje późniejszy HWM (2026-08-10)."""
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    dokument_id = _zarejestruj_recznie(cfg, xml_bytes, kontekst)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        dokumenty_model.powiaz_z_encja(conn, dokument_id, encja_typ="wyciag_bankowy", encja_id=7)
        conn.commit()
    finally:
        conn.close()

    wynik = _pull(cfg, srodowisko="test", client=_klient_z_faktura(xml_bytes, meta, "2026-08-10T00:00:00+00:00"))

    assert wynik.nowe == []
    assert len(wynik.konflikty_rejestru) == 1
    assert KSEF_ZAKUPU in wynik.konflikty_rejestru[0]
    assert not wynik.bez_zmian
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)).fetchone()[0] == 0
        punkt = conn.execute(
            "SELECT ostatnia_data_do FROM ksef_stan_pobierania WHERE srodowisko = 'test'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert punkt == "2026-08-02T00:00:00+00:00"


KSEF_NOWY_RODZAJ = "1111111111-20260802-010080615750-N1"
KSEF_VAT_PO_NOWYM = "3333333333-20260803-010080615751-V2"


@pytest.mark.parametrize(
    "typ_ksef, rodzaj_w_bazie",
    [
        ("Vat", "VAT"),
        ("Kor", "KOR"),
        ("Zal", "ZAL"),
        ("Roz", "ROZ"),
        ("Upr", "UPR"),
        ("KorZal", "KOR_ZAL"),
        ("KorRoz", "KOR_ROZ"),
    ],
)
def test_pull_zapisuje_rodzaj_faktury_w_pisowni_programu(cfg, typ_ksef, rodzaj_w_bazie):
    """KSeF podaje rodzaj jako `Kor` albo `KorZal`, a program porównuje z `KOR` i `KOR_ZAL`. Pull zapisuje rodzaj
    w pisowni programu, więc korekta i zaliczka z KSeF są rozpoznawane w KPiR i w księgach."""
    xml_bytes = _fa3_xml("1111111111", "FV/1/08/2026")
    meta = _meta(KSEF_ZAKUPU, "FV/1/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    meta["invoiceType"] = typ_ksef
    client = _klient_faktur(
        [meta], "2026-08-02T00:00:00+00:00", {KSEF_ZAKUPU: (xml_bytes, _skrot_naglowka(xml_bytes))}, []
    )

    wynik = _pull(cfg, srodowisko="test", client=client)

    assert wynik.nowe == [KSEF_ZAKUPU]
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        rodzaj = conn.execute(
            "SELECT rodzaj_faktury FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert rodzaj == rodzaj_w_bazie


def test_pull_korpef_z_bledna_struktura_zostaje_w_kwarantannie_jak_pef(cfg):
    """PEF ma inny schemat niż FA(3): rodzaj `KorPef` wchodzi do bazy w swojej pisowni, a XML z błędną strukturą
    idzie do kwarantanny. Księgowanie odmawia kodem `faktury.faktura_zakupu_xsd`."""
    meta = _meta(KSEF_ZAKUPU, "PEF/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    meta["invoiceType"] = "KorPef"
    client = _klient_faktur(
        [meta], "2026-08-02T00:00:00+00:00", {KSEF_ZAKUPU: (XML_ZLAMANY, _skrot_naglowka(XML_ZLAMANY))}, []
    )

    wynik = _pull(cfg, srodowisko="test", client=client)

    assert wynik.kwarantanna == [KSEF_ZAKUPU]
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wiersz = conn.execute(
            "SELECT id, rodzaj_faktury, status_walidacji_xsd FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_ZAKUPU,)
        ).fetchone()
        assert (wiersz[1], wiersz[2]) == ("KorPef", "blad")
        with pytest.raises(NieprawidloweDaneError) as blad:
            wymagaj_xsd_zakupu(conn, wiersz[0])
    finally:
        conn.close()
    assert blad.value.kod == "faktury.faktura_zakupu_xsd"


@pytest.mark.parametrize("typ_ksef", ["Nowy", None])
def test_pull_nieznany_rodzaj_nie_wstawia_faktury_i_stoi_punkt(cfg, typ_ksef):
    """Rodzaju spoza słownika (albo braku pola) nie da się zapisać w pisowni programu, więc faktura nie wchodzi
    do bazy i nie idzie do kwarantanny. Jej XML nie jest pobierany, a punkt ciągłości stoi przed jej datą
    utrwalenia. Następne faktury z tego pobrania wchodzą normalnie."""
    xml_nowy = _fa3_xml("1111111111", "FV/N/08/2026")
    meta_nowy = _meta(KSEF_NOWY_RODZAJ, "FV/N/08/2026", "1111111111", "2026-08-02T00:00:00+00:00")
    if typ_ksef is None:
        del meta_nowy["invoiceType"]
    else:
        meta_nowy["invoiceType"] = typ_ksef
    xml_vat = _fa3_xml("2222222222", "FV/V/08/2026")
    meta_vat = _meta(KSEF_VAT_PO_NOWYM, "FV/V/08/2026", "2222222222", "2026-08-03T00:00:00+00:00")
    pobrane: list[str] = []
    client = _klient_faktur(
        [meta_nowy, meta_vat],
        "2026-08-10T00:00:00+00:00",
        {
            KSEF_NOWY_RODZAJ: (xml_nowy, _skrot_naglowka(xml_nowy)),
            KSEF_VAT_PO_NOWYM: (xml_vat, _skrot_naglowka(xml_vat)),
        },
        pobrane,
    )

    wynik = _pull(cfg, srodowisko="test", client=client)

    assert wynik.nowe == [KSEF_VAT_PO_NOWYM]
    assert pobrane == [KSEF_VAT_PO_NOWYM]
    assert wynik.konflikty_rejestru == []
    assert len(wynik.nieznany_rodzaj) == 1
    assert KSEF_NOWY_RODZAJ in wynik.nieznany_rodzaj[0]
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute(
            "SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_NOWY_RODZAJ,)
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT count(*) FROM faktura_zakupu WHERE nr_ksef = ?", (KSEF_VAT_PO_NOWYM,)
        ).fetchone()[0] == 1
        assert ksef_pull._pobierz_stan(conn, "test") == datetime(2026, 8, 2, tzinfo=timezone.utc)
        dane = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ksef_pull_koniec' ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        assert json.loads(dane)["nieznany_rodzaj"] == 1
    finally:
        conn.close()


def test_wynik_pull_z_samym_nieznanym_rodzajem_nie_jest_bez_zmian():
    """Faktura o nieznanym rodzaju nie wstawiona do bazy to zmiana, którą trzeba pokazać: `bez_zmian` jest fałsz."""
    wynik = ksef_pull.WynikPull(srodowisko="test", okno_od=datetime.now(), okno_do=datetime.now())
    assert wynik.bez_zmian
    wynik.nieznany_rodzaj.append(f"{KSEF_NOWY_RODZAJ}: KSeF podał nieznany rodzaj faktury 'Nowy'")
    assert not wynik.bez_zmian
