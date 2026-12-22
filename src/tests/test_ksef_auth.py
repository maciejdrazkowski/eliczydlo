"""Testy ksef.auth: łańcuch uwierzytelnienia na zmockowanym transporcie
httpx (żadnego prawdziwego ruchu sieciowego — to jest w
test_ksef_e2e.py, oznaczone `@pytest.mark.ksef_test`)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree

from eliczydlo.bledy import SekretyError
from eliczydlo.core import config
from eliczydlo.ksef import auth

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
xsd = "src/eliczydlo/core/schematy_xsd"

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

def _przyszlosc(minuty: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minuty)).isoformat()

def _wygeneruj_p12(haslo: bytes | None) -> bytes:
    """Duplikat `test_core_sekrety.py::_wygeneruj_p12` — ten plik testuje
    inną warstwę (`ksef.auth`, nie `core.sekrety`), więc dostaje własną,
    małą kopię zamiast importu między plikami testów."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=(
            serialization.BestAvailableEncryption(haslo) if haslo else serialization.NoEncryption()
        ),
    )

@pytest.fixture
def cfg_z_jawnym_haslem_p12(tmp_path):
    """Wariant `cfg` z PRAWDZIWYM katalogiem sekretów, niesie realny
    `ksef-test.p12` zaszyfrowany hasłem zapisanym w `secrets.toml`
    jawnym tekstem — jedyny sposób, żeby `_pozyskaj_certyfikat` w ogóle
    dotarł do `core.sekrety.wczytaj_certyfikat_ksef` (bez pliku pada na
    fallback self-signed, który sekretów nie dotyka).

    Osobny szablon TOML zamiast podmiany `[sekrety] katalog` w
    `CONFIG_TOML` — sklejanie ścieżki ze zdublowanymi backslashami przez
    `str.replace` jest dokładnie tym typem błędu ucieczkowego, który
    łatwo psuje test po cichu; `Path.as_posix` nie ma tego problemu, bo TOML
    i tak czyta zwykły ukośnik na Windows."""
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
xsd = "src/eliczydlo/core/schematy_xsd"

[sekrety]
zrodlo = 'dpapi'
katalog = "{sekrety_dir.as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://mock-ksef-test/api/v2"

[ksef.srodowiska.prod]
base_url = "https://mock-ksef-prod/api/v2"
"""
    (tmp_path / "config.toml").write_text(toml, encoding="utf-8")
    return config.wczytaj(tmp_path)

_NS_DSIG = "http://www.w3.org/2000/09/xmldsig#"


def _sprawdz_zadanie_podpisu(request: httpx.Request, srodowisko: str) -> None:
    """Treść `/auth/xades-signature` to podpisany AuthTokenRequest z challengem i NIP-em z configu.
    `verifyCertificateChain` jest wyłączone tylko na test, na pozostałych środowiskach włączone."""
    oczekiwany = "false" if srodowisko == "test" else "true"
    assert request.url.params.get("verifyCertificateChain") == oczekiwany
    korzen = etree.fromstring(request.content)
    assert etree.QName(korzen).localname == "AuthTokenRequest"
    assert korzen.findtext(f"{{{auth.AUTH_NS}}}Challenge") == "test-challenge"
    assert korzen.findtext(f"{{{auth.AUTH_NS}}}ContextIdentifier/{{{auth.AUTH_NS}}}Nip") == "1122003017"
    assert korzen.find(f"{{{_NS_DSIG}}}Signature") is not None


def _sprawdz_bearer(request: httpx.Request) -> None:
    assert request.headers.get("Authorization") == "Bearer auth-tok"


def _mock_transport_auth_ok(rejestr_wywolan: list[str], srodowisko: str = "test") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        rejestr_wywolan.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "test-challenge", "timestamp": "2026-01-01T00:00:00Z"})
        if request.url.path.endswith("/auth/xades-signature"):
            _sprawdz_zadanie_podpisu(request, srodowisko)
            return httpx.Response(
                200,
                json={
                    "referenceNumber": "REF-1",
                    "authenticationToken": {"token": "auth-tok", "validUntil": _przyszlosc(5)},
                },
            )
        if request.url.path.endswith("/auth/REF-1"):
            _sprawdz_bearer(request)
            return httpx.Response(200, json={"status": {"code": 200, "description": "sukces"}})
        if request.url.path.endswith("/auth/token/redeem"):
            _sprawdz_bearer(request)
            return httpx.Response(
                200,
                json={
                    "accessToken": {"token": "access-tok", "validUntil": _przyszlosc(15)},
                    "refreshToken": {"token": "refresh-tok", "validUntil": _przyszlosc(60 * 24 * 7)},
                },
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    return httpx.MockTransport(handler)

def test_uwierzytelnij_zwraca_sesje(cfg):
    wywolania: list[str] = []
    client = httpx.Client(transport=_mock_transport_auth_ok(wywolania))

    sesja = auth.uwierzytelnij(cfg, srodowisko="test", client=client)

    assert sesja.access_token.token == "access-tok"
    assert sesja.refresh_token.token == "refresh-tok"
    assert wywolania == [
        "POST /api/v2/auth/challenge",
        "POST /api/v2/auth/xades-signature",
        "GET /api/v2/auth/REF-1",
        "POST /api/v2/auth/token/redeem",
    ]
    # Self-signed fallback (bez pliku .p12) nie dotyka sekretów w ogóle
    # — nic do zgłoszenia (kontrolna do testu niżej).
    assert sesja.ostrzezenia_bezpieczenstwa == ()

@pytest.mark.parametrize("srodowisko", ["test", "prod"])
def test_uwierzytelnij_wysyla_podpisany_zadanie_i_token_w_naglowku(cfg, monkeypatch, srodowisko):
    """R102#4: atrapa sprawdza treść i nagłówki, nie tylko kolejność wywołań. Na prod podpis
    idzie z weryfikacją łańcucha (`verifyCertificateChain=true`), na test bez niej."""
    monkeypatch.setattr(
        auth, "_pozyskaj_certyfikat", lambda _cfg, _srodowisko, nip: (*auth._cert_testowy_ephemeral(nip), None)
    )
    wywolania: list[str] = []
    client = httpx.Client(transport=_mock_transport_auth_ok(wywolania, srodowisko=srodowisko))

    sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=client)

    assert sesja.access_token.token == "access-tok"
    assert wywolania[1] == "POST /api/v2/auth/xades-signature"


def test_uwierzytelnij_z_jawnym_haslem_p12_niesie_ostrzezenie_w_sesji(
    cfg_z_jawnym_haslem_p12, capsys
):
    """ (bliźniak): `SesjaKSeF.ostrzezenia_bezpieczenstwa` jest
    JEDYNYM kanałem tego ostrzeżenia — `core.sekrety._haslo_p12` nie ma
    już własnego `print`. Dowód od strony odbiorcy: `uwierzytelnij`
    zwraca ostrzeżenie w wyniku, a NIC nie idzie na stdout stąd (drukuje
    dopiero CLI, z pola wyniku — patrz `test_cli_ksef_dosylka_bledy.py`/
    `test_cli_faktury_wystaw_ostrzezenie_bialej_listy.py` dla wzorca
    „terminal jako jedyny dziś odbiorca")."""
    wywolania: list[str] = []
    client = httpx.Client(transport=_mock_transport_auth_ok(wywolania))

    sesja = auth.uwierzytelnij(cfg_z_jawnym_haslem_p12, srodowisko="test", client=client)

    assert len(sesja.ostrzezenia_bezpieczenstwa) == 1
    ostrzezenie = sesja.ostrzezenia_bezpieczenstwa[0]
    assert "jawnym tekstem" in ostrzezenie
    assert "ksef-test.p12" in ostrzezenie
    # Samo hasło nigdy nie trafia do komunikatu ani na stdout.
    assert "tajne-haslo" not in ostrzezenie
    assert capsys.readouterr().out == ""


def test_uwierzytelnij_plaski_certyfikat_odmawia_zamiast_self_signed(cfg_z_jawnym_haslem_p12):
    """Certyfikat w starym, płaskim układzie katalogu sekretów nie jest brakiem
    certyfikatu: na środowisku testowym fallback self-signed zmilczałby prawdziwy plik.
    Odmowa podaje, gdzie plik przenieść, a łącze nie idzie do sieci."""
    cfg = cfg_z_jawnym_haslem_p12
    for plik in cfg.sekrety_katalog.iterdir():
        plik.rename(cfg.sekrety_katalog_wspolny / plik.name)
    client = httpx.Client(transport=httpx.MockTransport(_bez_sieci))

    with pytest.raises(SekretyError) as blad:
        auth.uwierzytelnij(cfg, srodowisko="test", client=client)

    assert str(cfg.sekrety_katalog_wspolny / "ksef-test.p12") in str(blad.value)
    assert str(cfg.sekrety_katalog / "ksef-test.p12") in str(blad.value)


def _bez_sieci(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"nie powinno dojść do sieci: {request.url}")


def test_uwierzytelnij_xades_signature_odrzucone_rzuca(cfg):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "x", "timestamp": "2026-01-01T00:00:00Z"})
        if request.url.path.endswith("/auth/xades-signature"):
            return httpx.Response(400, json={"status": {"code": 400, "description": "zly podpis"}})
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(auth.KsefError, match="xades-signature"):
        auth.uwierzytelnij(cfg, srodowisko="test", client=client)

def test_uwierzytelnij_status_niepowodzenia_rzuca(cfg):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "x", "timestamp": "2026-01-01T00:00:00Z"})
        if request.url.path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200, json={"referenceNumber": "REF-2", "authenticationToken": {"token": "auth-tok"}}
            )
        if request.url.path.endswith("/auth/REF-2"):
            return httpx.Response(
                200, json={"status": {"code": 400, "description": "Nieważny certyfikat"}}
            )
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(auth.KsefError, match="nieudane"):
        auth.uwierzytelnij(cfg, srodowisko="test", client=client)

def test_prod_bez_certyfikatu_rzuca_bez_fallbacku(cfg):
    """Zasada: self-signed fallback działa wyłącznie
    na teście, produkcja bez prawdziwego certyfikatu ma się zatrzymać."""
    client = httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(AssertionError("nie powinno być żadnego wywołania sieciowego"))))
    with pytest.raises(auth.KsefError, match="prod"):
        auth.uwierzytelnij(cfg, srodowisko="prod", client=client)

def test_odswiez_zwraca_nowy_access_token_stary_refresh(cfg):
    stara_sesja = auth.SesjaKSeF(
        access_token=auth.TokenSesyjny("stary-access", datetime.now(timezone.utc)),
        refresh_token=auth.TokenSesyjny("refresh-tok", datetime.now(timezone.utc) + timedelta(days=7)),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer refresh-tok"
        return httpx.Response(200, json={"accessToken": {"token": "nowy-access", "validUntil": _przyszlosc(15)}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    nowa_sesja = auth.odswiez(cfg, stara_sesja, srodowisko="test", client=client)

    assert nowa_sesja.access_token.token == "nowy-access"
    assert nowa_sesja.refresh_token.token == "refresh-tok"

def test_zapewnij_swiezy_token_nie_odswieza_gdy_wazny(cfg):
    sesja = auth.SesjaKSeF(
        access_token=auth.TokenSesyjny("access", datetime.now(timezone.utc) + timedelta(minutes=30)),
        refresh_token=auth.TokenSesyjny("refresh", datetime.now(timezone.utc) + timedelta(days=7)),
    )
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(AssertionError("nie powinno odświeżać")))
    )
    wynik = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko="test", client=client)
    assert wynik is sesja

def test_zapewnij_swiezy_token_odswieza_gdy_wygasa(cfg):
    sesja = auth.SesjaKSeF(
        access_token=auth.TokenSesyjny("stary", datetime.now(timezone.utc) - timedelta(seconds=1)),
        refresh_token=auth.TokenSesyjny("refresh", datetime.now(timezone.utc) + timedelta(days=7)),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"accessToken": {"token": "swiezy", "validUntil": _przyszlosc(15)}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    wynik = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko="test", client=client)
    assert wynik.access_token.token == "swiezy"

def test_algorytm_podpisu_idzie_za_typem_klucza():
    """Certyfikat uwierzytelniający wydany przez CCK KSeF ma klucz EC
    P-256, a nie RSA (sprawdzone na certyfikacie wydanym na
    NIP 1122003017). Zaszyty na stałe `rsa-sha256` przechodził tylko
    dlatego, że fallback testowy generuje RSA — produkcja wywaliłaby się
    przy pierwszym podpisie."""
    klucz_ec = ec.generate_private_key(ec.SECP256R1())
    assert auth._algorytm_podpisu(klucz_ec) == "ecdsa-sha256"

    klucz_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert auth._algorytm_podpisu(klucz_rsa) == "rsa-sha256"

def test_algorytm_podpisu_odmawia_nieznanego_typu():
    """Klucz spoza `sekrety.KluczPodpisu` to błąd programisty, nie stan
    wejścia — ma polecieć TypeError, a nie cichy podpis byle czym."""
    with pytest.raises(TypeError, match="nie ma przypisanego algorytmu"):
        auth._algorytm_podpisu(object())  # type: ignore[arg-type]

def test_podpis_xades_prawdziwym_kluczem_ec_niesie_ecdsa():
    """Dowód od strony wyniku, nie deklaracji: podpisany XML ma w środku
    `ecdsa-sha256` i nie ma `rsa-sha256`."""
    klucz = ec.generate_private_key(ec.SECP256R1())
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test ec")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=5))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(klucz, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")

    xml = auth._zbuduj_auth_token_request("challenge-1", "1122003017")
    podpisany = auth._podpisz_xades(xml, cert_pem, klucz).decode("utf-8")

    assert "ecdsa-sha256" in podpisany
    assert "rsa-sha256" not in podpisany
