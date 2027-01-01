"""E2E wniosków o certyfikaty na prawdziwym `api-test.ksef.mf.gov.pl`.

Uruchamiać ręcznie: `pytest -m ksef_test tests/test_ksef_certyfikaty_e2e.py -v -s`.
Dowód pełnej drogi „wejście bez .p12": self-signed fallback na środowisku
testowym uwierzytelnia program, program składa wniosek o certyfikat,
czeka na wystawienie, pobiera go i zapisuje do katalogu sekretów, a kolejne
uwierzytelnienie BIEGNIE JUŻ Z TEGO PLIKU (fallback przestaje być używany).
Szczegóły markerów: `tests/POMINIETE.md`."""

from __future__ import annotations

import base64
import random

import httpx
import pytest
from cryptography import x509

from eliczydlo.core import config, sekrety
from eliczydlo.ksef import auth, certyfikaty
from tests.stare_fikstury import REPO_ROOT

pytestmark = pytest.mark.ksef_test


def _losowy_nip() -> str:
    """Syntetyczny NIP z poprawną sumą kontrolną (wagi 6,5,7,2,3,4,5,6,7,
    ostatnia cyfra dopełnia do wielokrotności 11), a cyfry 2 i 3 nie są obie zerem (TNrNIP
    ze schematu FA(3)) — środowisko TE nie jest odizolowane między integratorami, więc testy
    używają losowych NIP."""
    while True:
        cyfry = [random.randint(1, 9)] + [random.randint(0, 9) for _ in range(8)]
        suma = sum(w * c for w, c in zip((6, 5, 7, 2, 3, 4, 5, 6, 7), cyfry))
        kontrolna = suma % 11
        if kontrolna < 10 and (cyfry[1], cyfry[2]) != (0, 0):
            return "".join(str(c) for c in cyfry) + str(kontrolna)


@pytest.fixture
def cfg_izolowany(tmp_path) -> config.Konfiguracja:
    """Config jak w `test_ksef_e2e`, ale z LOSOWYM syntetycznym NIP-em i
    katalogiem sekretów pod `tmp_path` — wniosek zapisuje tam pliki."""
    prawdziwy = config.wczytaj(REPO_ROOT)
    (tmp_path / "config.toml").write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "Wniosek Certyfikat Test"
nip = "{_losowy_nip()}"
regon = "0"
pkd = "0"

[dzialalnosc]
data_rozpoczecia = 2026-01-01

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / 'sekrety').as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "{prawdziwy.ksef_base_url('test')}"

[ksef.srodowiska.prod]
base_url = "{prawdziwy.ksef_base_url('prod')}"
""",
        encoding="utf-8",
    )
    yield config.wczytaj(tmp_path)


def test_wniosek_o_certyfikat_authentication_konczy_plikiem_p12(cfg_izolowany):
    """Pełna droga: auth bez pliku (self-signed fallback TE) → wniosek
    (Authentication) → wystawienie → pobranie → `ksef-test.p12` → logowanie
    JUŻ TYM PLIKIEM."""
    assert sekrety.wczytaj_certyfikat_ksef(cfg_izolowany, "test") is None
    sesja0 = auth.uwierzytelnij(cfg_izolowany, srodowisko="test")
    assert sesja0.access_token.token

    with httpx.Client(timeout=certyfikaty._HTTP_TIMEOUT_S) as http:
        wynik = certyfikaty.zloz_i_zapisz(
            cfg_izolowany, "test", "authentication", "eliczydlo-test-1", client=http
        )

    plik_p12 = sekrety.sciezka_sekretu(cfg_izolowany, "ksef-test.p12")
    assert wynik.sciezka_p12 == plik_p12
    assert plik_p12.is_file()
    assert not certyfikaty._sciezka_klucza_oczekujacego(
        cfg_izolowany, "test", "authentication"
    ).exists()

    wczytany = sekrety.wczytaj_certyfikat_ksef(cfg_izolowany, "test")
    assert wczytany is not None
    # Certyfikat wystawiony przez KSeF (nie self-signed): wydawca != podmiot.
    cert = x509.load_pem_x509_certificate(wczytany.cert_pem.encode("ascii"))
    assert cert.subject != cert.issuer

    # Kolejne uwierzytelnienie biegnie z zapisanego certyfikatu, nie z
    # fallbacku: sesja z prawdziwym tokenem na tym samym podmiocie.
    sesja2 = auth.uwierzytelnij(cfg_izolowany, srodowisko="test")
    assert sesja2.access_token.token
    assert not sesja2.ostrzezenia_bezpieczenstwa


def test_wniosek_o_certyfikat_offline_konczy_plikiem_offline_p12(cfg_izolowany):
    """Certyfikat Offline (typ 2, podpis KOD II przy fakturach offline24)
    też da się pozyskać przez API: ląduje w `ksef-offline-test.p12`, a plik
    logowania nie powstaje."""
    sesja0 = auth.uwierzytelnij(cfg_izolowany, srodowisko="test")
    assert sesja0.access_token.token

    with httpx.Client(timeout=certyfikaty._HTTP_TIMEOUT_S) as http:
        wynik = certyfikaty.zloz_i_zapisz(
            cfg_izolowany, "test", "offline", "eliczydlo-offline-1", client=http
        )

    plik_offline = sekrety.sciezka_sekretu(cfg_izolowany, "ksef-offline-test.p12")
    assert plik_offline.is_file()
    assert wynik.sciezka_p12 == plik_offline
    assert sekrety.sciezka_sekretu(cfg_izolowany, "ksef-test.p12").is_file() is False

    cert = x509.load_der_x509_certificate(
        base64.b64decode(_pobierz_cert_b64(cfg_izolowany, wynik.numer_seryjny))
    )
    assert cert.subject != cert.issuer


def _pobierz_cert_b64(cfg, numer_seryjny: str) -> str:
    sesja = auth.uwierzytelnij(cfg, srodowisko="test")
    from eliczydlo.ksef import ponawianie

    base_url = cfg.ksef_base_url("test")
    with httpx.Client(timeout=certyfikaty._HTTP_TIMEOUT_S) as http:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/certificates/retrieve",
                json={"certificateSerialNumbers": [numer_seryjny]},
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/certificates/retrieve",
            wyjatek=lambda odpowiedz, komunikat: AssertionError(komunikat),
        )
    assert r.status_code == 200, r.text
    for pozycja in r.json()["certificates"]:
        if pozycja["certificateSerialNumber"] == numer_seryjny:
            return pozycja["certificate"]
    raise AssertionError(f"KSeF nie zwrócił certyfikatu {numer_seryjny}: {r.text}")
