"""Narzędzie testowe (nie część pakietu `eliczydlo`): wystawia JEDNĄ
minimalną fakturę FA(3) na `api-test.ksef.mf.gov.pl` z syntetycznego
kontekstu sprzedawcy na rzecz naszego prawdziwego NIP (1122003017) jako
nabywcy — dokładnie kryterium akceptacji z założeń: "wystawienie
faktury testowej na siebie z drugiego kontekstu".

 buduje wyłącznie ODBIÓR faktur zakupowych (`ksef.pull`) — pełny
generator/wysyłkę FA(3) robi dopiero (`faktury`). Ten skrypt to
świadomie osobny, jednorazowy "harness" testowy (analogiczny do
`spike_xades_ksef_test.py`), nie produkcyjny kod wysyłki — używa
gotowego, zweryfikowanego przez MF szablonu faktury z
`CIRFMF/ksef-client-csharp` zamiast budować generator FA(3) od zera.

Przebieg (`sesja-interaktywna.md`, `bezpieczenstwo/klucze-publiczne-do-szyfrowania.md`):
1. Uwierzytelnienie jako syntetyczny sprzedawca (self-signed cert,
   `eliczydlo.ksef.auth.uwierzytelnij(..., nip=SPRZEDAWCA_NIP)`).
2. Pobranie klucza publicznego MF (`usage=SymmetricKeyEncryption`).
3. Wygenerowanie klucza AES-256 + IV, zaszyfrowanie klucza RSA-OAEP-SHA256.
4. Otwarcie sesji interaktywnej (`POST /sessions/online`, schema FA(3)).
5. Zaszyfrowanie faktury AES-256-CBC/PKCS7, wysyłka (`POST .../invoices`).
6. Zamknięcie sesji, polling statusu do przetworzenia.

Wynik (numer KSeF nadanej faktury) NIE jest tu odbierany — to właśnie
sprawdza `eliczydlo.ksef.pull.pull` z osobnego, prawdziwego testu
(`pytest -m ksef_test`), uwierzytelnionego jako nasz właściwy NIP.
"""

from __future__ import annotations

import base64
import os
import sys
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509 import load_der_x509_certificate

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.ksef import auth  # noqa: E402

BUYER_NIP = "1122003017"  # nasz prawdziwy NIP — nabywca
FAKTURA_SZABLON = (Path(__file__).parent / "_fa3_szablon_seed.xml").read_text(encoding="utf-8")


def log(etykieta: str, wartosc: object = "") -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {etykieta} {wartosc}", flush=True)


def _losowy_nip() -> str:
    """NIP syntetyczny z poprawną sumą kontrolną (wagi 6,5,7,2,3,4,5,6,7 mod 11)."""
    import random

    wagi = [6, 5, 7, 2, 3, 4, 5, 6, 7]
    baza = [random.randint(0, 9) for _ in range(9)]
    if baza[0] == 0:
        baza[0] = random.randint(1, 9)
    suma = sum(w * c for w, c in zip(wagi, baza))
    kontrolna = suma % 11
    if kontrolna == 10:
        baza[-1] = (baza[-1] + 1) % 10
        suma = sum(w * c for w, c in zip(wagi, baza))
        kontrolna = suma % 11
    return "".join(map(str, baza)) + str(kontrolna)


def pobierz_klucz_symetryczny_mf(http: httpx.Client, base_url: str) -> tuple[RSAPublicKey, str]:
    """Zwraca (klucz_publiczny_rsa, publicKeyId) dla usage=SymmetricKeyEncryption,
    wybierając certyfikat o najpóźniejszej dacie validFrom (zalecenie dokumentu).

    Zwraca obiekt klucza (`RSAPublicKey`), NIE surowe bajty (stara
    adnotacja `tuple[bytes, str]` była fałszywa — `cert.public_key`
    zawsze zwraca obiekt klucza z metodą `.encrypt`, wołaną niżej w
    `main`; `bytes` nie ma takiej metody, mypy to wyłapał). `cert.
    public_key` z biblioteki `cryptography` deklaruje szerszy typ
    zwrotny (RSA/DSA/EC/Ed25519/...) — sprawdzenie `isinstance` niżej
    jest więc kontrolą FAKTU o certyfikacie MF, nie tylko uciszeniem
    typu: jeśli MF kiedyś wyda ten certyfikat na innej krzywej, OAEP
    niżej i tak by się wywrócił — lepiej jawnym błędem tutaj."""
    r = http.get(f"{base_url}/security/public-key-certificates")
    r.raise_for_status()
    kandydaci = [c for c in r.json() if "SymmetricKeyEncryption" in c.get("usage", [])]
    if not kandydaci:
        raise RuntimeError("Brak certyfikatu MF dla usage=SymmetricKeyEncryption")
    wybrany = max(kandydaci, key=lambda c: c["validFrom"])
    cert_der = base64.b64decode(wybrany["certificate"])
    cert = load_der_x509_certificate(cert_der)
    klucz = cert.public_key()
    if not isinstance(klucz, RSAPublicKey):
        raise RuntimeError(
            f"Certyfikat MF (usage=SymmetricKeyEncryption) niesie klucz "
            f"{type(klucz).__name__}, nie RSA — OAEP w main() wymaga RSA."
        )
    return klucz, wybrany["publicKeyId"]


def main() -> int:
    cfg = core_config.wczytaj()
    base_url = cfg.ksef_base_url("test")
    sprzedawca_nip = _losowy_nip()
    numer_faktury = f"FV/SEED-{int(time.time())}"

    log("KROK 1: uwierzytelnienie jako syntetyczny sprzedawca NIP", sprzedawca_nip)
    http = httpx.Client(timeout=30.0)
    sesja_sprzedawcy = auth.uwierzytelnij(cfg, srodowisko="test", client=http, nip=sprzedawca_nip)
    log("  OK, access token uzyskany")

    log("KROK 2: pobranie klucza publicznego MF (SymmetricKeyEncryption)")
    klucz_publiczny_mf, public_key_id = pobierz_klucz_symetryczny_mf(http, base_url)
    log("  publicKeyId:", public_key_id)

    aes_key = os.urandom(32)
    aes_iv = os.urandom(16)
    encrypted_symmetric_key = klucz_publiczny_mf.encrypt(
        aes_key,
        asym_padding.OAEP(
            mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )

    log("KROK 3: otwarcie sesji interaktywnej (formCode FA(3))")
    r = http.post(
        f"{base_url}/sessions/online",
        json={
            "formCode": {"systemCode": "FA (3)", "schemaVersion": "1-0E", "value": "FA"},
            "encryption": {
                "encryptedSymmetricKey": base64.b64encode(encrypted_symmetric_key).decode(),
                "initializationVector": base64.b64encode(aes_iv).decode(),
            },
        },
        headers=sesja_sprzedawcy.naglowek_autoryzacji,
    )
    log("  status:", r.status_code)
    log("  body:", r.text[:500])
    r.raise_for_status()
    session_ref = r.json()["referenceNumber"]

    log("KROK 4: budowa i szyfrowanie faktury FA(3)", f"sprzedawca={sprzedawca_nip} nabywca={BUYER_NIP} numer={numer_faktury}")
    teraz = datetime.now(timezone.utc)
    faktura_xml = FAKTURA_SZABLON.format(
        nip_sprzedawcy=sprzedawca_nip,
        nip_nabywcy=BUYER_NIP,
        numer_faktury=numer_faktury,
        data_wytworzenia=teraz.strftime("%Y-%m-%dT%H:%M:%SZ"),
        data_wystawienia=teraz.strftime("%Y-%m-%d"),
    ).encode("utf-8")

    from eliczydlo.core.xsd import WalidatorXSD  # noqa: E402 (import lokalny — tylko ten skrypt)

    walidator = WalidatorXSD(cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd")
    wynik_xsd = walidator.waliduj(faktura_xml)
    if not wynik_xsd.ok:
        log("BLAD: zbudowana faktura nie przechodzi lokalnej walidacji XSD", wynik_xsd.bledy[:3])
        return 1
    log("  lokalna walidacja XSD: OK")

    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    faktura_wypelniona = padder.update(faktura_xml) + padder.finalize()
    szyfrator = Cipher(algorithms.AES(aes_key), modes.CBC(aes_iv)).encryptor()
    faktura_zaszyfrowana = szyfrator.update(faktura_wypelniona) + szyfrator.finalize()

    invoice_hash = base64.b64encode(sha256(faktura_xml).digest()).decode()
    encrypted_hash = base64.b64encode(sha256(faktura_zaszyfrowana).digest()).decode()

    log("KROK 5: wysłanie faktury do sesji", session_ref)
    r = http.post(
        f"{base_url}/sessions/online/{session_ref}/invoices",
        json={
            "invoiceHash": invoice_hash,
            "invoiceSize": len(faktura_xml),
            "encryptedInvoiceHash": encrypted_hash,
            "encryptedInvoiceSize": len(faktura_zaszyfrowana),
            "encryptedInvoiceContent": base64.b64encode(faktura_zaszyfrowana).decode(),
        },
        headers=sesja_sprzedawcy.naglowek_autoryzacji,
    )
    log("  status:", r.status_code)
    log("  body:", r.text[:1000])
    r.raise_for_status()

    log("KROK 6: zamknięcie sesji")
    r = http.post(f"{base_url}/sessions/online/{session_ref}/close", headers=sesja_sprzedawcy.naglowek_autoryzacji)
    log("  status:", f"{r.status_code} {r.text[:300]}")
    r.raise_for_status()

    log("KROK 7: polling statusu sesji do przetworzenia")
    ksef_number = None
    for probka in range(30):
        r = http.get(f"{base_url}/sessions/{session_ref}", headers=sesja_sprzedawcy.naglowek_autoryzacji)
        if r.status_code < 400:
            dane = r.json()
            kod = dane.get("status", {}).get("code")
            log(f"  próba {probka}: kod {kod}", dane.get("status", {}).get("description"))
            if kod == 200:
                r2 = http.get(f"{base_url}/sessions/{session_ref}/invoices", headers=sesja_sprzedawcy.naglowek_autoryzacji)
                if r2.status_code < 400:
                    faktury = r2.json()
                    log("  faktury sesji:", faktury)
                    lista = faktury.get("invoices") if isinstance(faktury, dict) else faktury
                    if lista:
                        ksef_number = lista[0].get("ksefNumber")
                break
            if isinstance(kod, int) and kod >= 400:
                log("BLAD: sesja zakończona niepowodzeniem", dane)
                return 1
        time.sleep(3)

    print("\n=== WYNIK SEED ===")
    print(f"sprzedawca_nip={sprzedawca_nip}")
    print(f"nabywca_nip={BUYER_NIP}")
    print(f"numer_faktury={numer_faktury}")
    print(f"ksef_number={ksef_number}")
    return 0 if ksef_number else 1


if __name__ == "__main__":
    sys.exit(main())
