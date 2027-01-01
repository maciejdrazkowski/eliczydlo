"""Testy `jpk.szyfrowanie` — ZIP + AES-256-CBC + RSA certyfikatem MF.

Szyfrowanie sprawdzane na operacjach odwrotnych i na liczbach liczonych
niezależnie (`hashlib`, `zipfile`), bez sieci: certyfikaty MF leżą w pakiecie
(`jpk/certyfikaty/`), a klucz RSA do round-tripu generuje test sam.
AES-256-CBC/PKCS#7 i RSA PKCS#1 v1.5 to kontrakt schemy InitUpload MF
(atrybuty `EncryptionKey` i element `AES`) — ich zmiana to zmiana wysyłki,
nie wybór programu."""

from __future__ import annotations

import base64
import datetime
import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import VatJpkError
from eliczydlo.jpk import szyfrowanie

_KLUCZ = bytes(range(32))
_IV = bytes(range(16))
_DANE = b"przykladowa-deklaracja-jpk-v7m" * 7


# --- AES-256-CBC ------------------------------------------------------------


def test_aes_round_trip_zwraca_dokladnie_te_same_bajty():
    szyfrogram = szyfrowanie.aes_szyfruj(_DANE, _KLUCZ, _IV)

    assert szyfrowanie.aes_odszyfruj(szyfrogram, _KLUCZ, _IV) == _DANE


def test_aes_szyfrogram_ma_wielokrotnosc_bloku_i_nie_zawiera_jawnego_tekstu():
    szyfrogram = szyfrowanie.aes_szyfruj(_DANE, _KLUCZ, _IV)

    assert len(szyfrogram) % 16 == 0
    assert len(szyfrogram) == (len(_DANE) // 16 + 1) * 16  # PKCS#7 doszedł nowy blok
    assert _DANE[:8] not in szyfrogram


def test_aes_zly_klucz_daje_odmowe_zanim_cos_zaszyfruje():
    with pytest.raises(VatJpkError, match="32 B"):
        szyfrowanie.aes_szyfruj(_DANE, _KLUCZ[:31], _IV)
    with pytest.raises(VatJpkError, match="16 B"):
        szyfrowanie.aes_szyfruj(_DANE, _KLUCZ, _IV[:15])


# --- nazwy pliku i części ---------------------------------------------------


def test_czysta_nazwa_pliku_przepuszcza_nazwe_z_generatora():
    assert szyfrowanie.czysta_nazwa_pliku("JPK_V7M_2026-08.xml") == "JPK_V7M_2026-08.xml"


def test_czysta_nazwa_pliku_czysci_znaki_spoza_wzorca_i_dokleja_xml():
    assert szyfrowanie.czysta_nazwa_pliku("katalog/dekla racja?.xml") == "dekla_racja_.xml"
    assert szyfrowanie.czysta_nazwa_pliku("plik") == "plik.xml"


def test_czysta_nazwa_pliku_odmawia_nazwy_dluzszej_niz_55():
    with pytest.raises(VatJpkError, match="5-55"):
        szyfrowanie.czysta_nazwa_pliku("a" * 53 + ".xml")  # 57 znaków po czyszczeniu


def test_nazwa_czesci_liczy_zgodnie_z_przykladami_mf():
    assert szyfrowanie.nazwa_czesci("jpk.xml", 1) == "jpk1.zip"
    assert szyfrowanie.nazwa_czesci("JPK_V7M_2026-08.xml", 1) == "JPK_V7M_2026-081.zip"


# --- ZIP --------------------------------------------------------------------


def test_zip_xml_pakuje_jeden_wpis_o_tej_samej_nazwie_i_tresci():
    archiwum = szyfrowanie.zip_xml(_DANE, "JPK_V7M_2026-08.xml")

    with zipfile.ZipFile(io.BytesIO(archiwum)) as z:
        assert z.namelist() == ["JPK_V7M_2026-08.xml"]
        assert z.read("JPK_V7M_2026-08.xml") == _DANE


# --- RSA --------------------------------------------------------------------


def _certyfikat_z_klucza(klucz_publiczny) -> bytes:
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-lokalny")])
    teraz = datetime.datetime.now(datetime.UTC)
    klucz_podpisujacy = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz_publiczny)
        .serial_number(x509.random_serial_number())
        .not_valid_before(teraz - datetime.timedelta(days=1))
        .not_valid_after(teraz + datetime.timedelta(days=1))
        .sign(klucz_podpisujacy, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )


def test_rsa_zaszyfruj_daje_szyfrogram_odszyfywalny_kluczem_prywatnym():
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certyfikat = _certyfikat_z_klucza(klucz.public_key())

    szyfrogram = szyfrowanie.rsa_zaszyfruj(certyfikat, _KLUCZ)

    assert len(szyfrogram) == 256  # rozmiar klucza RSA 2048
    assert (
        klucz.decrypt(szyfrogram, asym_padding.PKCS1v15())
        == _KLUCZ
    )


def test_klucz_publiczny_odmawia_certyfikatu_nie_rsa():
    klucz_ec = ec.generate_private_key(ec.SECP256R1())
    certyfikat = _certyfikat_z_klucza(klucz_ec.public_key())

    with pytest.raises(VatJpkError, match="RSA"):
        szyfrowanie.klucz_publiczny(certyfikat)


# --- certyfikaty MF z pakietu -----------------------------------------------


def test_certyfikat_mf_test_i_prod_istnieja_i_niosa_klucz_rsa():
    # Oba certyfikaty z pakietu wygasają 7.07.2027. Bez jawnej daty test padałby po tym dniu, a nie z powodu kodu,
    # więc sprawdzamy istnienie i klucz na dacie właściwości certyfikatu (2026-09-01).
    for srodowisko in ("test", "prod"):
        certyfikat = szyfrowanie.certyfikat_mf(srodowisko, dzisiaj=datetime.date(2026, 9, 1))
        klucz = szyfrowanie.klucz_publiczny(certyfikat)
        assert klucz.key_size >= 2048
        assert b"BEGIN CERTIFICATE" in certyfikat


def test_certyfikat_mf_nieobecny_to_odmowa(tmp_path, monkeypatch):
    monkeypatch.setattr(szyfrowanie, "_KATALOG_CERTYFIKATOW", tmp_path)

    with pytest.raises(VatJpkError, match="certyfikat"):
        szyfrowanie.certyfikat_mf("test")


# --- sumy kontrolne ---------------------------------------------------------


def test_sha256_b64_i_md5_b64_licza_jak_hashlib():
    dane = b"kontrolne-bajty"
    assert szyfrowanie.sha256_b64(dane) == base64.b64encode(hashlib.sha256(dane).digest()).decode()
    assert szyfrowanie.md5_b64(dane) == base64.b64encode(hashlib.md5(dane).digest()).decode()


# --- cały pipeline ----------------------------------------------------------

_PRZYKLAD_MF = Path(__file__).resolve().parent / "golden" / "jpk_v7m3_przyklad-mf.xml"


def test_szyfruj_paczke_zwraca_czesci_do_odczytu_tym_samym_kluczem(monkeypatch):
    xml = _PRZYKLAD_MF.read_bytes()
    # Certyfikat MF podmieniony na własny: tylko wtedy da się odszyfrować to, co RSA zaszyfrował w potoku.
    klucz_mf = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certyfikat_lokalny = _certyfikat_z_klucza(klucz_mf.public_key())
    monkeypatch.setattr(
        szyfrowanie, "certyfikat_mf", lambda srodowisko, *, dzisiaj=None: certyfikat_lokalny
    )

    paczka = szyfrowanie.szyfruj_paczke(xml, "test", "JPK_V7M_2026-02.xml")

    assert paczka.nazwa_wpisu == "JPK_V7M_2026-02.xml"
    assert len(paczka.klucz_aes) == 32 and len(paczka.iv) == 16
    archiwum = szyfrowanie.aes_odszyfruj(paczka.zaszyfrowane, paczka.klucz_aes, paczka.iv)
    with zipfile.ZipFile(io.BytesIO(archiwum)) as z:
        assert z.read("JPK_V7M_2026-02.xml") == xml
    # Klucz RSA z potoku odszyfrowuje dokładnie klucz AES (a nie iv ani nowe losowe bajty).
    assert len(paczka.klucz_aes_zaszyfrowany) == 256
    assert klucz_mf.decrypt(paczka.klucz_aes_zaszyfrowany, asym_padding.PKCS1v15()) == paczka.klucz_aes


def test_szyfruj_paczke_odmawia_czesci_ponad_limit(monkeypatch):
    monkeypatch.setattr(szyfrowanie, "LIMIT_CZESCI_BAJTY", 16)

    with pytest.raises(VatJpkError, match="limit"):
        szyfrowanie.szyfruj_paczke(_DANE, "test", "jpk.xml")
