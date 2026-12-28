"""Testy core.sekrety: wczytanie certyfikatu KSeF z pliku .p12."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import SekretyError
from eliczydlo.core import config, sekrety


def _wygeneruj_p12(haslo: bytes | None) -> bytes:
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
def cfg(tmp_path):
    sekrety_dir = tmp_path / "sekrety"
    sekrety_dir.mkdir()
    (tmp_path / "config.toml").write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "test"
nip = "0000000000"
regon = "0"
pkd = "0"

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
base_url = "https://ksef-test.mf.gov.pl/api"

[ksef.srodowiska.prod]
base_url = "https://ksef.mf.gov.pl/api"
""",
        encoding="utf-8",
    )
    konfiguracja = config.wczytaj(tmp_path)
    # Docelowy układ per podmiot: materiał leży w `{katalog}/{NIP}`.
    # Stary, płaski układ ma własny test regresji w
    # `test_izolacja_dwoch_podmiotow.py`, żeby te tutaj mierzyły JEDNĄ
    # rzecz naraz.
    konfiguracja.sekrety_katalog.mkdir(parents=True, exist_ok=True)
    return konfiguracja


def test_brak_pliku_p12_zwraca_none(cfg):
    assert sekrety.wczytaj_certyfikat_ksef(cfg, "test") is None


def test_wczytuje_cert_bez_hasla(cfg):
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(_wygeneruj_p12(None))

    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "test")

    assert wynik is not None
    assert "BEGIN CERTIFICATE" in wynik.cert_pem
    # Klucz prywatny NIE jest serializowany — zostaje obiektem
    # `cryptography` i nie ląduje w pamięci jako niemutowalny napis
    # `signxml` przyjmuje go w tej postaci.
    assert hasattr(wynik.klucz, "private_bytes")
    assert not hasattr(wynik, "key_pem")


def test_wczytuje_cert_z_haslem_z_secrets_toml(cfg):
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_prod = "tajne-haslo"\n', encoding="utf-8"
    )

    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "prod")

    assert wynik is not None
    assert "BEGIN CERTIFICATE" in wynik.cert_pem


def test_zle_haslo_rzuca_sekrety_error(cfg):
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"prawdziwe-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_prod = "zle-haslo"\n', encoding="utf-8"
    )

    with pytest.raises(SekretyError):
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")


def test_uszkodzony_plik_p12_rzuca_sekrety_error(cfg):
    (cfg.sekrety_katalog / "ksef-test.p12").write_bytes(b"to nie jest plik p12")

    with pytest.raises(SekretyError):
        sekrety.wczytaj_certyfikat_ksef(cfg, "test")


@pytest.mark.windows
def test_haslo_dpapi_ma_pierwszenstwo_i_nie_lezy_jawnie(cfg):
    """ zadanie: hasło do.p12 przestaje leżeć jawnym tekstem.

: pierwsza wersja tego testu zapisywała WYŁĄCZNIE wpis DPAPI —
    bez konkurencyjnego jawnego wpisu nie było tu żadnego pierwszeństwa
    do udowodnienia, tylko „DPAPI działa, gdy jest jedyne", więc
    odwrócona kolejność sprawdzania przechodziłaby niezauważona (patrz
    mutacja niżej — dowiedzione: ten test zostawał zielony pod
    odwróceniem, a `test_uszkodzony_szyfrogram_dpapi_jest_bledem_a_nie_
    cichym_zejsciem_na_jawne` niżej łapał to przypadkiem, dowodząc innej
    rzeczy). Teraz plik ma OBA wpisy naraz, a jawny ma ŚWIADOMIE złe
    hasło — jeśli DPAPI kiedyś przestanie wygrywać, program spróbuje
    otworzyć .p12 złym hasłem i rzuci `SekretyError`, nie przejdzie po
    cichu."""
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    wpis = sekrety.zaszyfruj_haslo_p12(cfg, "prod", "tajne-haslo")
    assert wpis.startswith("haslo_p12_prod_dpapi = ")
    assert "tajne-haslo" not in wpis

    (cfg.sekrety_katalog / "secrets.toml").write_text(
        f'[ksef]\n{wpis}\nhaslo_p12_prod = "zle-haslo-nie-powinno-zadzialac"\n',
        encoding="utf-8",
    )
    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "prod")
    assert wynik is not None
    assert "BEGIN CERTIFICATE" in wynik.cert_pem
    # Droga DPAPI nie ma niczego do zgłoszenia — ostrzeżenie jest
    # rezerwowane dla ścieżki jawnego hasła, sprawdzonej niżej.
    assert wynik.ostrzezenie_bezpieczenstwa is None


def test_uszkodzony_szyfrogram_dpapi_jest_bledem_a_nie_cichym_zejsciem_na_jawne(cfg):
    """Uszkodzony szyfrogram nie może po cichu przepuścić programu dalej —
    ani spaść na jawny wpis, gdyby ktoś zostawił oba."""
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_prod_dpapi = "AAAAAAAAAAAAAAAA"\n'
        'haslo_p12_prod = "tajne-haslo"\n',
        encoding="utf-8",
    )
    with pytest.raises(SekretyError, match="dpapi"):
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")


_PREFIKS_ATRAPY = b"ATRAPA-DPAPI:"


def _atrapa_dpapi(monkeypatch) -> None:
    """Atrapa `core.dpapi` na każdym systemie. Szyfr to base64 z prefiksem, a odszyfrowanie bez prefiksu
    podnosi `SekretyError` jak prawdziwe DPAPI przy uszkodzonym szyfrogramie. Dzięki temu droga DPAPI
    biegnie w CI na Linuksie, a prawdziwy szyfr zostaje na laptopie (`pytest.mark.windows`)."""

    def zaszyfruj(jawne: bytes) -> str:
        return base64.b64encode(_PREFIKS_ATRAPY + jawne).decode("ascii")

    def odszyfruj(szyfrogram_b64: str) -> bytes:
        try:
            surowe = base64.b64decode(szyfrogram_b64, validate=True)
        except ValueError as blad:
            raise SekretyError("atrapa: szyfrogram nie jest base64", kod="test.atrapa_dpapi") from blad
        if not surowe.startswith(_PREFIKS_ATRAPY):
            raise SekretyError("atrapa: szyfrogram nie pochodzi z zaszyfruj", kod="test.atrapa_dpapi")
        return surowe[len(_PREFIKS_ATRAPY) :]

    monkeypatch.setattr(sekrety.dpapi, "zaszyfruj", zaszyfruj)
    monkeypatch.setattr(sekrety.dpapi, "odszyfruj", odszyfruj)


def test_haslo_dpapi_okrezne_na_atrapie(cfg, monkeypatch):
    """Zapis i odczyt hasla DPAPI na atrapie. Wpis DPAPI wygrywa z jawnym, który ma świadomie złe hasło:
    gdyby program wybrał jawny, `.p12` by się nie otworzyło i test by padl."""
    _atrapa_dpapi(monkeypatch)
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    wpis = sekrety.zaszyfruj_haslo_p12(cfg, "prod", "tajne-haslo")
    assert wpis.startswith("haslo_p12_prod_dpapi = ")
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        f'[ksef]\n{wpis}\nhaslo_p12_prod = "zle-haslo-nie-powinno-zadzialac"\n',
        encoding="utf-8",
    )

    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "prod")

    assert wynik is not None
    assert "BEGIN CERTIFICATE" in wynik.cert_pem
    assert wynik.ostrzezenie_bezpieczenstwa is None


def test_uszkodzony_szyfrogram_dpapi_na_atrapie_jest_bledem(cfg, monkeypatch):
    """Uszkodzony szyfrogram DPAPI przerywa odczyt nawet przy poprawnym haśle jawnym obok. Test z `windows`
    nie biegnie na Linuksie, więc ta ścieżka jest sprawdzona przez atrapę, a nie przez brak DPAPI."""
    _atrapa_dpapi(monkeypatch)
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_prod_dpapi = "AAAAAAAAAAAAAAAA"\nhaslo_p12_prod = "tajne-haslo"\n',
        encoding="utf-8",
    )

    with pytest.raises(SekretyError, match="nie daje się odszyfrować"):
        sekrety.wczytaj_certyfikat_ksef(cfg, "prod")


def test_jawne_haslo_nadal_dziala_ale_ostrzega(cfg, capsys):
    """Pliku sekretów właściciela nie wolno unieruchomić zmianą w
    programie — stary wpis działa, ale głośno.

: głośno znaczy dziś `wynik.ostrzezenie_bezpieczenstwa`, NIE
    `print` — funkcja domenowa nie ma odbiorcy w GUI (wątek roboczy),
    tylko w terminalu CLI (`_zablokuj_siec_httpx`-owy powód co: kto
    faktycznie woła tę funkcję, rozstrzyga `ksef.auth`/GUI, nie ona
    sama). `capsys` sprawdza więc, że NIC nie poszło na stdout stąd —
    odbiorca dostaje ostrzeżenie wyłącznie przez wartość zwróconą."""
    (cfg.sekrety_katalog / "ksef-prod.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_prod = "tajne-haslo"\n', encoding="utf-8"
    )
    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "prod")
    assert wynik is not None
    assert wynik.ostrzezenie_bezpieczenstwa is not None
    assert "jawnym tekstem" in wynik.ostrzezenie_bezpieczenstwa
    assert "ksef-prod.p12" in wynik.ostrzezenie_bezpieczenstwa
    # Samo hasło nigdy nie trafia do komunikatu.
    assert "tajne-haslo" not in wynik.ostrzezenie_bezpieczenstwa
    assert capsys.readouterr().out == ""


def test_haslo_demo_w_jawnym_tekscie_ostrzega_bez_rady_o_szyfrowaniu(cfg):
    """Na demo hasło do `.p12` leży jawnie w `secrets.toml`. Ostrzeżenie o tym mówi, ale nie każe użyć
    `sekrety zaszyfruj-haslo-p12`, bo to polecenie nie przyjmuje środowiska demo. Przed poprawką tekst dla demo
    był ten sam co dla prod, więc asercja o braku rady pada."""
    (cfg.sekrety_katalog / "ksef-demo.p12").write_bytes(_wygeneruj_p12(b"tajne-haslo"))
    (cfg.sekrety_katalog / "secrets.toml").write_text(
        '[ksef]\nhaslo_p12_demo = "tajne-haslo"\n', encoding="utf-8"
    )
    wynik = sekrety.wczytaj_certyfikat_ksef(cfg, "demo")
    assert wynik is not None
    ostrzezenie = wynik.ostrzezenie_bezpieczenstwa
    assert ostrzezenie is not None
    assert "jawnym tekstem" in ostrzezenie
    assert "ksef-demo.p12" in ostrzezenie
    assert "zaszyfruj-haslo-p12" not in ostrzezenie
    assert "tajne-haslo" not in ostrzezenie


def _cert_der(klucz, serial: int) -> bytes:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test offline")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(klucz.public_key())
        .serial_number(serial)
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(klucz, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


def test_offline_brak_pliku_zwraca_none(cfg):
    assert sekrety.wczytaj_certyfikat_offline_ksef(cfg, "test") is None


def test_wazne_do_offline_czyta_date_z_certyfikatu_bez_hasla(cfg):
    """Certyfikat z `_cert_der` wygasa za jeden dzień od teraz. Data wraca bez klucza, a brak pliku to `None`."""
    klucz = ec.generate_private_key(ec.SECP256R1())
    sekrety.zapisz_p12_ksef(cfg, "ksef-offline-test.p12", cert_der=_cert_der(klucz, 5), klucz=klucz, srodowisko="test")

    wazne_do = sekrety.wazne_do_offline_ksef(cfg, "test")

    assert wazne_do is not None
    assert wazne_do.date() == (datetime.now(timezone.utc) + timedelta(days=1)).date()
    assert sekrety.wazne_do_offline_ksef(cfg, "prod") is None


@pytest.mark.parametrize(
    ("serial", "oczekiwany"),
    [(0x5, "05"), (0x0ABC, "0ABC"), (0x01F20A5D352AE590, "01F20A5D352AE590")],
)
def test_offline_numer_seryjny_hex_wielkimi_z_parzysta_liczba_cyfr(cfg, serial, oczekiwany):
    """Zapis i odczyt tą samą drogą co u programu: numer seryjny w KOD II to hex
    wielkimi literami z parzystą liczbą cyfr, bez zgadywania wiodącego zera."""
    klucz = ec.generate_private_key(ec.SECP256R1())
    sekrety.zapisz_p12_ksef(
        cfg, "ksef-offline-test.p12", cert_der=_cert_der(klucz, serial), klucz=klucz, srodowisko="test"
    )

    wynik = sekrety.wczytaj_certyfikat_offline_ksef(cfg, "test")

    assert wynik is not None
    assert wynik.numer_seryjny == oczekiwany
    assert isinstance(wynik.klucz, ec.EllipticCurvePrivateKey)


def test_offline_klucz_ec_innej_krzywej_to_odmowa(cfg):
    klucz = ec.generate_private_key(ec.SECP384R1())
    sekrety.zapisz_p12_ksef(cfg, "ksef-offline-test.p12", cert_der=_cert_der(klucz, 7), klucz=klucz, srodowisko="test")

    with pytest.raises(SekretyError) as blad:
        sekrety.wczytaj_certyfikat_offline_ksef(cfg, "test")
    assert blad.value.kod == "sekrety.certyfikat_offline_zla_krzywa"


def test_offline_rsa_1024_to_odmowa(cfg):
    """Dokumentacja KSeF wymaga RSA min. 2048 bitów; słabszy klucz nie podpisze KOD II."""
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    sekrety.zapisz_p12_ksef(cfg, "ksef-offline-test.p12", cert_der=_cert_der(klucz, 7), klucz=klucz, srodowisko="test")

    with pytest.raises(SekretyError) as blad:
        sekrety.wczytaj_certyfikat_offline_ksef(cfg, "test")
    assert blad.value.kod == "sekrety.certyfikat_offline_za_krotki_klucz"
