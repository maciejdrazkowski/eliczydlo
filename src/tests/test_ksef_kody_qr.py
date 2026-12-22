"""Kody QR faktury wg `kody-qr.md` (dokumentacja KSeF): KOD I i KOD II.

Podpis KOD II sprawdza polecenie `openssl`, czyli implementacja inna niż
`cryptography`, którą podpisuje program. Gdy `openssl` brakuje, test ma się
wywrócić z komunikatem, a nie przejść bez dowodu."""

from __future__ import annotations

import base64
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from eliczydlo.bledy import FakturyError, KsefError
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.faktury import wizualizacja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.wizualizacja import generuj_pdf, kod_i_url, pdf_bez_kodu_ii
from eliczydlo.ksef import kody_qr
from tests.test_faktury_wizualizacja import _przechwyc_teksty

NIP = "1122003017"
NIP_NABYWCY = "1111111111"
NUMER_SERYJNY = "01F20A5D352AE590"
XML = b"<Faktura>kod-ii</Faktura>"

# Przykład z `kody-qr.md`: data 01-02-2026, NIP 1111111111, certyfikat 01F20A5D352AE590,
# skrót pliku faktury w Base64URL i podpis RSA-PSS 2048 (256 bajtów, 342 znaki bez `=`).
DOC_SKROT = "UtQp9Gpc51y-u3xApZjIjgkpZ01js-J8KflSPW8WzIE"
DOC_PODPIS = (
    "mSkm_XmM9fq7PgAJwiL32L9ujhyguOEV48cDB0ncemD2r9TMGa3lr0iRoFk588agCi8QPsOuscUY1rZ7ff76STbGquO-gZtQys5_fHdf2HUfDqPqVTnUS6HknBu0zLkyf9ygoW7WbH06Ty_8BgQTlOmJFzNWSt9WZa7tAGuAE9JOooNps-KG2PYkkIP4q4jPMp3FKypAygHVnXtS0RDGgOxhhM7LWtFP7D-dWINbh5yXD8Lr-JVbeOpyQjHa6WmMYavCDQJ3X_Z-iS01LZu2s1B3xuOykl1h0sLObCdADrbxOONsXrvQa61Xt_rxyprVraj2Uf9pANQgR4-12HEcMw"
)


def _dane() -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP, nazwa="kowalski.example Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=NIP_NABYWCY, nazwa="Gmina Testowa", adres_l1="ul. Urz\u0119dowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Us\u0142uga testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1500.00"),
                stawka_vat="zw",
            ),
        ),
    )


def _b64url_dekoduj(tekst: str) -> bytes:
    return base64.urlsafe_b64decode(tekst + "=" * (-len(tekst) % 4))


def _sciezka_z_url(url: str) -> str:
    """Ciąg, który dokumentacja każe podpisać: URL bez `https://` i bez podpisu."""
    return url[len("https://"): url.rindex("/")]


def _der_ecdsa(surowy: bytes) -> bytes:
    """r || s (P1363) zapisane jako ASN.1 DER SEQUENCE, bo tego oczekuje `openssl dgst`."""

    def liczba(wartosc: int) -> bytes:
        bajty = wartosc.to_bytes((wartosc.bit_length() + 7) // 8 or 1, "big")
        if bajty[0] & 0x80:
            bajty = b"\x00" + bajty
        return b"\x02" + bytes([len(bajty)]) + bajty

    tresc = liczba(int.from_bytes(surowy[:32], "big")) + liczba(int.from_bytes(surowy[32:], "big"))
    return b"\x30" + bytes([len(tresc)]) + tresc


def _openssl_weryfikuje(katalog: Path, pub_pem: bytes, dane: bytes, podpis: bytes, *opcje: str) -> bool:
    if shutil.which("openssl") is None:
        pytest.fail("Brak polecenia openssl: bez niego podpis KOD II nie jest niezale\u017cnie sprawdzony.")
    (katalog / "pub.pem").write_bytes(pub_pem)
    (katalog / "dane.bin").write_bytes(dane)
    (katalog / "podpis.bin").write_bytes(podpis)
    wynik = subprocess.run(
        [
            "openssl", "dgst", "-sha256", "-verify", str(katalog / "pub.pem"),
            "-signature", str(katalog / "podpis.bin"), *opcje, str(katalog / "dane.bin"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return wynik.returncode == 0


def _pub_pem(klucz) -> bytes:
    return klucz.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


_OPCJE_PSS = ("-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32", "-sigopt", "rsa_mgf1_md:sha256")


# --- KOD I -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("srodowisko", "host"),
    [
        ("test", "qr-test.ksef.mf.gov.pl"),
        ("demo", "qr-demo.ksef.mf.gov.pl"),
        ("prod", "qr.ksef.mf.gov.pl"),
    ],
)
def test_host_kodu_qr_dla_kazdego_srodowiska(srodowisko, host):
    assert kody_qr.host_kodu_qr(srodowisko) == host


def test_nieznane_srodowisko_to_odmowa_z_kodem():
    with pytest.raises(KsefError) as blad:
        kody_qr.host_kodu_qr("sandbox")
    assert blad.value.kod == "ksef.kod_qr_srodowisko"


def test_kod_i_demo_nie_idzie_pod_host_produkcyjny():
    url = kod_i_url("demo", NIP, date(2026, 8, 25), XML)
    assert url.startswith(f"https://qr-demo.ksef.mf.gov.pl/invoice/{NIP}/25-08-2026/")


# --- KOD II: format wg dokumentacji ----------------------------------------


def test_sciezka_kod_ii_zgodna_z_przykladem_dokumentacji():
    sciezka = kody_qr.sciezka_kodu_ii("test", NIP_NABYWCY, NUMER_SERYJNY, DOC_SKROT)
    assert sciezka == (
        "qr-test.ksef.mf.gov.pl/certificate/Nip/1111111111/1111111111/01F20A5D352AE590/"
        "UtQp9Gpc51y-u3xApZjIjgkpZ01js-J8KflSPW8WzIE"
    )


def test_adres_kod_ii_ze_znanym_podpisem_zgodny_z_przykladem_dokumentacji():
    """Podpis z dokumentacji ma 342 znaki Base64URL bez dopełnienia, czyli 256 bajtów
    (RSA 2048). Adres składa się tak samo jak w przykładzie."""
    assert len(DOC_PODPIS) == 342
    assert "=" not in DOC_PODPIS
    url = kody_qr.zloz_url_kod_ii(kody_qr.sciezka_kodu_ii("test", NIP_NABYWCY, NUMER_SERYJNY, DOC_SKROT), DOC_PODPIS)
    assert url == (
        "https://qr-test.ksef.mf.gov.pl/certificate/Nip/1111111111/1111111111/01F20A5D352AE590/"
        f"UtQp9Gpc51y-u3xApZjIjgkpZ01js-J8KflSPW8WzIE/{DOC_PODPIS}"
    )


# --- KOD II: podpis sprawdzony przez openssl ---------------------------------


def test_podpis_ecdsa_p256_to_r_s_base64url_i_openssl_go_przyjmuje(tmp_path):
    klucz = ec.generate_private_key(ec.SECP256R1())
    sciezka = kody_qr.sciezka_kodu_ii("test", NIP, NUMER_SERYJNY, DOC_SKROT)

    podpis = kody_qr.podpisz(klucz, sciezka)

    surowy = _b64url_dekoduj(podpis)
    assert len(surowy) == 64  # r i s po 32 bajty, IEEE P1363, nie DER
    assert "=" not in podpis
    assert _openssl_weryfikuje(tmp_path, _pub_pem(klucz), sciezka.encode("ascii"), _der_ecdsa(surowy))
    # Podpis jest przypięty do ścieżki: inna ścieżka już nie przejdzie.
    assert not _openssl_weryfikuje(
        tmp_path, _pub_pem(klucz), (sciezka + "x").encode("ascii"), _der_ecdsa(surowy)
    )


def test_podpis_rsa_pss_2048_zgodny_z_parametrami_dokumentacji_i_openssl(tmp_path):
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sciezka = kody_qr.sciezka_kodu_ii("test", NIP, NUMER_SERYJNY, DOC_SKROT)

    podpis = kody_qr.podpisz(klucz, sciezka)

    surowy = _b64url_dekoduj(podpis)
    assert len(surowy) == 256
    assert "=" not in podpis
    assert _openssl_weryfikuje(tmp_path, _pub_pem(klucz), sciezka.encode("ascii"), surowy, *_OPCJE_PSS)
    assert not _openssl_weryfikuje(
        tmp_path, _pub_pem(klucz), (sciezka + "x").encode("ascii"), surowy, *_OPCJE_PSS
    )


def test_kod_ii_url_z_kluczem_demo_ma_podpis_na_swojej_sciezce(tmp_path):
    klucz = ec.generate_private_key(ec.SECP256R1())

    url = kody_qr.kod_ii_url("demo", NIP, NUMER_SERYJNY, DOC_SKROT, klucz)

    assert url.startswith(
        f"https://qr-demo.ksef.mf.gov.pl/certificate/Nip/{NIP}/{NIP}/{NUMER_SERYJNY}/{DOC_SKROT}/"
    )
    surowy = _b64url_dekoduj(url.rsplit("/", 1)[1])
    assert _openssl_weryfikuje(tmp_path, _pub_pem(klucz), _sciezka_z_url(url).encode("ascii"), _der_ecdsa(surowy))


# --- PDF: KOD II i odmowa --------------------------------------------------


def test_pdf_offline_bez_numeru_i_bez_certyfikatu_nie_powstaje(tmp_path):
    assert pdf_bez_kodu_ii(offline=True, nr_ksef=None, kod_ii=None) is True
    assert pdf_bez_kodu_ii(offline=True, nr_ksef="KSEF-1", kod_ii=None) is False
    assert pdf_bez_kodu_ii(offline=False, nr_ksef=None, kod_ii=None) is False

    sciezka = tmp_path / "offline.pdf"
    with pytest.raises(FakturyError) as blad:
        generuj_pdf(_dane(), XML, srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=sciezka, offline=True)

    assert blad.value.kod == "faktury.pdf_bez_kodu_ii"
    assert not sciezka.exists()


def test_pdf_offline_z_numerem_ksef_bez_certyfikatu_ma_sam_kod_i(tmp_path, monkeypatch):
    teksty = _przechwyc_teksty(monkeypatch)
    sciezka = tmp_path / "wyslana.pdf"

    generuj_pdf(_dane(), XML, srodowisko="test", nr_ksef="KSEF-1", sciezka_wyjsciowa=sciezka, offline=True)

    assert sciezka.is_file()
    assert "CERTYFIKAT" not in teksty


def test_pdf_offline_z_certyfikatem_rysuje_kod_ii_pod_napisem_certyfikat(tmp_path, monkeypatch):
    urls: list[str] = []
    oryginalny_qr = wizualizacja._qr_reader

    def zapamietaj(url: str):
        urls.append(url)
        return oryginalny_qr(url)

    monkeypatch.setattr(wizualizacja, "_qr_reader", zapamietaj)
    teksty = _przechwyc_teksty(monkeypatch)
    klucz = ec.generate_private_key(ec.SECP256R1())

    generuj_pdf(
        _dane(), XML, srodowisko="demo", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "f.pdf",
        offline=True, kod_ii=CertyfikatOffline(klucz=klucz, numer_seryjny=NUMER_SERYJNY),
    )

    url_i = next(u for u in urls if "/invoice/" in u)
    url_ii = next(u for u in urls if "/certificate/" in u)
    assert url_i == kod_i_url("demo", NIP, date(2026, 8, 25), XML)
    assert url_i.startswith("https://qr-demo.ksef.mf.gov.pl/invoice/")
    assert url_ii.startswith(
        f"https://qr-demo.ksef.mf.gov.pl/certificate/Nip/{NIP}/{NIP}/{NUMER_SERYJNY}/{kody_qr.skrot_faktury(XML)}/"
    )
    assert "CERTYFIKAT" in teksty
    assert "OFFLINE" in teksty
    surowy = _b64url_dekoduj(url_ii.rsplit("/", 1)[1])
    assert _openssl_weryfikuje(tmp_path, _pub_pem(klucz), _sciezka_z_url(url_ii).encode("ascii"), _der_ecdsa(surowy))


def test_pdf_faktury_online_nie_dostaje_kod_ii_nawet_z_certyfikatem(tmp_path, monkeypatch):
    teksty = _przechwyc_teksty(monkeypatch)
    klucz = ec.generate_private_key(ec.SECP256R1())

    generuj_pdf(
        _dane(), XML, srodowisko="test", nr_ksef="KSEF-1", sciezka_wyjsciowa=tmp_path / "o.pdf",
        offline=False, kod_ii=CertyfikatOffline(klucz=klucz, numer_seryjny=NUMER_SERYJNY),
    )

    assert "CERTYFIKAT" not in teksty
