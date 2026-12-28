"""Szyfrowanie pliku JPK przed wysyłką na bramkę e-Dokumenty MF.

Kolejność operacji jest narzucona przez specyfikację usługi e-Dokumenty
(komunikat MF „Aktualizacja certyfikatu klucza publicznego do usługi
e-dokumenty.mf.gov.pl (JPK, CUK, ALK)" i wydane przez MF przykłady
InitUpload): XML pakowany jest do jednowpisowego archiwum ZIP, archiwum
szyfrowane AES-256-CBC z losowym kluczem (32 B) i wektorem IV (16 B),
a sam klucz AES szyfrowany RSA (PKCS#1 v1.5) kluczem publicznym MF z
certyfikatu wydanego dla danego środowiska. Odszyfrowanie jest możliwe
wyłącznie dla MF, bo klucz AES nigdy nie wychodzi z programu w postaci
jawnej poza metadanymi wysyłki.

Autoryzacja bez podpisu (osoba fizyczna) używa TEGO SAMEGO klucza i IV do
zaszyfrowania dokumentu DaneAutoryzujace (SIG-2008_v2-0), który trafia do
elementu ``AuthData`` metadanych — patrz ``jpk.metadane``.

Wzorce: laravel-jpk (MIT, ``src/Support/Crypto.php``) i jdg-ksiegowy (MIT,
``mf_gateway/crypto.py``); oba przenoszone z zachowaniem informacji o
prawach autorskich w stopce tego pliku.
"""

# Elementy przepływu i nazewnictwa pól pochodzą z dwóch implementacji
# na licencji MIT: Beziworld/laravel-jpk (Copyright Beziworld) oraz
# dithiothreitol/jdg-ksiegowy (Copyright autorów repozytorium); kod
# przepisany do Pythona na potrzeby tego programu.

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from eliczydlo.bledy import VatJpkError
from eliczydlo.podatki.momenty import dzien_w_polsce

#: Wzorzec nazwy pliku z pola ``FileName`` schemy InitUpload MF:
#: [a-zA-Z0-9_.\-]{5,55}. Do nazwy części dochodzi przyrostek (``1.zip``),
#: więc ograniczenie długości sprawdzane jest dopiero po jego dodaniu.
_WZORZEC_NAZWY_PLIKU = re.compile(r"[a-zA-Z0-9_.\-]{5,55}")

#: Największa część ZIP-a, po zaszyfrowaniu mieszcząca się w limicie
#: 60 MB na plik wysyłany do Azure Blob (60 * 1024 * 1024 minus zapas na
#: bloki AES). Program dziś odmawia większych plików zamiast ich dzielić:
#: miesięczny JPK_V7M ma pojedyncze MB, a dzielenie bez testu na środku
#: MF byłoby zgadywaniem (zostaje w „zostało" pliku wynikowego).
LIMIT_CZESCI_BAJTY = 62914544

_ROZMIAR_KLUCZA_AES = 32
_ROZMIAR_IV = 16

#: Katalog z certyfikatami kluczy publicznych MF wydawanymi per
#: środowisko. Pliki są częścią pakietu (``package-data`` w pyproject).
_KATALOG_CERTYFIKATOW = Path(__file__).resolve().parent / "certyfikaty"




@dataclass(frozen=True)
class PaczkaZaszyfrowana:
    """Jeden plik JPK przygotowany do wysyłki: ZIP + szyfrogram + klucz."""

    #: Zaszyfrowane archiwum ZIP — to idzie na Azure Blob.
    zaszyfrowane: bytes
    #: Klucz sesyjny AES-256 (32 B) — jawny, użyty też do AuthData.
    klucz_aes: bytes
    #: Wektor inicjalizacyjny (16 B) — jawnie do metadanych (pole IV).
    iv: bytes
    #: Klucz AES zaszyfrowany RSA kluczem publicznym MF — do metadanych.
    klucz_aes_zaszyfrowany: bytes
    #: Nazwa wpisu w archiwum ZIP (plik XML deklaracji).
    nazwa_wpisu: str


def czysta_nazwa_pliku(nazwa: str) -> str:
    """Nazwa pliku XML deklaracji spełniająca wzorzec schemy InitUpload.

    Nazwa z generatora (``JPK_V7M_{okres}.xml``) przechodzi wzorzec sama
    z siebie; czyszczenie jest tu dla plików spoza generatora (kolumna
    ``sciezka_xml`` pisana ręcznie przy importzie). Znaki poza
    ``[a-zA-Z0-9_.-]`` zamieniane na ``_``, brak końcówki ``.xml``
    doklejany. Za długa albo za krótka po czyszczeniu to ODMOWA —
    obcięcie zmieniłoby nazwę, którą użytkownik widzi w eksportach,
    a skrócona nazwa w metadanych i w archiwum muszą być TA SAMA,
    bo MF liczy z niej nazwę części do porównania z InitUpload."""
    czysta = re.sub(r"[^a-zA-Z0-9_.\-]", "_", Path(nazwa).name)
    if not czysta.lower().endswith(".xml"):
        czysta += ".xml"
    if not _WZORZEC_NAZWY_PLIKU.fullmatch(czysta):
        raise VatJpkError(
            f"Nazwa pliku deklaracji {czysta!r} nie spełnia wzorca schemy "
            "InitUpload ([a-zA-Z0-9_.-], 5-55 znaków). Zmień nazwę pliku "
            "XML JPK — ta sama nazwa idzie do metadanych i do archiwum ZIP.",
            kod="jpk.szyfrowanie.nazwa_pliku",
        )
    return czysta


def nazwa_czesci(nazwa_pliku: str, numer: int) -> str:
    """Nazwa zaszyfrowanej części według konwencji z przykładów MF
    (``jpk.xml`` -> ``jpk1.zip``): podstawa bez ``.xml`` plus numer."""
    podstawa = czysta_nazwa_pliku(nazwa_pliku).removesuffix(".xml")
    return f"{podstawa}{numer}.zip"


def zip_xml(xml: bytes, nazwa_wpisu: str) -> bytes:
    """Pakuje plik XML do jednowpisowego archiwum ZIP (DEFLATE).

    Bramka przyjmuje wyłącznie archiwum; sam XML na blobie nie jest
    akceptowany. DEFLATE zgodnie z przykładami MF (archiwum jest potem
    szyfrowane, więc kompresja zmniejsza szyfrogram)."""
    bufor = io.BytesIO()
    with zipfile.ZipFile(bufor, "w", zipfile.ZIP_DEFLATED) as archiwum:
        archiwum.writestr(nazwa_wpisu, xml)
    return bufor.getvalue()


def aes_szyfruj(dane: bytes, klucz: bytes, iv: bytes) -> bytes:
    """AES-256-CBC z dopełnieniem PKCS#7 — szyfrogram BEZ dołączonego IV
    (IV idzie jawnie do metadanych InitUpload)."""
    _sprawdz_dlugosci(klucz, iv)
    dopełniacz = padding.PKCS7(algorithms.AES.block_size).padder()
    wypełnione = dopełniacz.update(dane) + dopełniacz.finalize()
    szyfr = Cipher(algorithms.AES(klucz), modes.CBC(iv)).encryptor()
    return szyfr.update(wypełnione) + szyfr.finalize()


def aes_odszyfruj(dane: bytes, klucz: bytes, iv: bytes) -> bytes:
    """Operacja odwrotna — używana przez testy do dowodu round-trip."""
    _sprawdz_dlugosci(klucz, iv)
    szyfr = Cipher(algorithms.AES(klucz), modes.CBC(iv)).decryptor()
    wypełnione = szyfr.update(dane) + szyfr.finalize()
    dopełniacz = padding.PKCS7(algorithms.AES.block_size).unpadder()
    return dopełniacz.update(wypełnione) + dopełniacz.finalize()


def rsa_zaszyfruj(certyfikat: bytes, dane: bytes) -> bytes:
    """Szyfruje ``dane`` RSA PKCS#1 v1.5 kluczem publicznym z certyfikatu
    (PEM albo DER) — tak idzie klucz AES do elementu ``EncryptionKey``."""
    klucz = klucz_publiczny(certyfikat)
    return klucz.encrypt(dane, asym_padding.PKCS1v15())


def klucz_publiczny(certyfikat: bytes) -> RSAPublicKey:
    """Klucz publiczny RSA z certyfikatu PEM/DER albo z surowego klucza.

    Odmowa, gdy materiał nie jest RSA: specyfikacja bramki nie zna innego
    algorytmu szyfrowania klucza sesyjnego (atrybuty ``EncryptionKey``:
    algorithm=RSA, mode=ECB, padding=PKCS#1), a wysyłka klucza AES
    innym algorytmem skończyłaby się odrzuceniem PO utworzeniu sesji."""
    #: Wcześniejsze wąskie typowanie by wpadało w konflikt unii zwracanych
    #: przez `load_*_public_key` (DH/DSA/ECC/Ed25519 obok RSA); odmowa RSA
    #: niżej robi właściwe zawężenie, więc tu wystarczy `object`.
    klucz: object
    if certyfikat.lstrip().startswith(b"-----BEGIN"):
        if b"CERTIFICATE" in certyfikat:
            klucz = x509.load_pem_x509_certificate(certyfikat).public_key()
        else:
            from cryptography.hazmat.primitives import serialization

            klucz = serialization.load_pem_public_key(certyfikat)
    else:
        try:
            klucz = x509.load_der_x509_certificate(certyfikat).public_key()
        except ValueError:
            from cryptography.hazmat.primitives import serialization

            klucz = serialization.load_der_public_key(certyfikat)
    if not isinstance(klucz, RSAPublicKey):
        raise VatJpkError(
            "Certyfikat klucza publicznego MF nie zawiera klucza RSA — "
            "bramka e-Dokumenty przyjmuje wyłącznie RSA (PKCS#1 v1.5).",
            kod="jpk.szyfrowanie.certyfikat_nie_rsa",
        )
    return klucz


def certyfikat_mf(srodowisko: str, *, dzisiaj: date | None = None) -> bytes:
    """Certyfikat klucza publicznego MF do szyfrowania klucza AES.

    ``mf-{srodowisko}.pem`` leży w pakiecie. Certyfikat produkcyjny
    pochodzi z Plików do pobrania strony JPK_VAT podatki.gov.pl
    („jpk_e_dokumenty_mf_gov_pl_certum_2025.zip", wydany przez Certum,
    ważny do 07.07.2027); testowy jest identyczny bajt w bajt w dwóch
    niezależnych repozytoriach na licencji MIT. Brak pliku to odmowa:
    wysyłka bez szyfrowania klucza AES nie istnieje."""
    certyfikat = _wczytaj_certyfikat_mf(srodowisko)
    klucz_publiczny(certyfikat)
    _sprawdz_waznosc_certyfikatu(
        certyfikat, srodowisko, dzisiaj or dzien_w_polsce(datetime.now(UTC).isoformat())
    )
    return certyfikat


def _wczytaj_certyfikat_mf(srodowisko: str) -> bytes:
    """Bajty ``mf-{srodowisko}.pem`` z pakietu. Brak pliku to odmowa: bez certyfikatu nie ma szyfrowania klucza AES."""
    ścieżka = _KATALOG_CERTYFIKATOW / f"mf-{srodowisko}.pem"
    try:
        return ścieżka.read_bytes()
    except FileNotFoundError:
        raise VatJpkError(
            f"Brak certyfikatu klucza publicznego MF dla środowiska "
            f"{srodowisko!r} (oczekiwany plik {ścieżka}). Bez niego klucz "
            "AES nie idzie na bramkę — podmień plik na świeży z "
            "podatki.gov.pl (JPK_VAT, Pliki do pobrania) albo z komunikatu "
            "o aktualizacji certyfikatu.",
            kod="jpk.szyfrowanie.brak_certyfikatu",
        ) from None


def data_wygasniecia_certyfikatu_mf(srodowisko: str) -> date:
    """Ostatni dzień ważności certyfikatu MF (`notAfter`) dla środowiska. Skrzynka liczy od tej daty ostrzeżenie."""
    return _data_wygasniecia(_wczytaj_certyfikat_mf(srodowisko), srodowisko)


def _data_wygasniecia(certyfikat: bytes, srodowisko: str) -> date:
    try:
        return x509.load_pem_x509_certificate(certyfikat).not_valid_after_utc.date()
    except ValueError as blad:
        raise VatJpkError(
            f"Certyfikat klucza publicznego MF dla środowiska {srodowisko!r} nie jest "
            f"certyfikatem X.509 ({blad}), więc nie wiadomo, do kiedy jest ważny.",
            kod="jpk.szyfrowanie.certyfikat_bez_waznosci",
        ) from blad


def _sprawdz_waznosc_certyfikatu(certyfikat: bytes, srodowisko: str, dzisiaj: date) -> None:
    """Certyfikat po końcu ważności (`notAfter`) odmawia: bramka nie przyjmie klucza AES
    zaszyfrowanego kluczem, którego MF już nie uznaje. Ostatni dzień ważności jest jeszcze dobry."""
    wygasa = _data_wygasniecia(certyfikat, srodowisko)
    if dzisiaj > wygasa:
        raise VatJpkError(
            f"Certyfikat klucza publicznego MF dla środowiska {srodowisko!r} wygasł "
            f"{wygasa.isoformat()}. Wysyłka JPK bez nowego certyfikatu jest odmowiona; "
            "zaktualizuj program do wersji z nowym certyfikatem.",
            kod="jpk.szyfrowanie.certyfikat_wygasl",
        )


def sha256_b64(dane: bytes) -> str:
    """SHA-256 jako Base64 — ``HashValue`` dokumentu w InitUpload."""
    return base64.b64encode(hashlib.sha256(dane).digest()).decode("ascii")


def md5_b64(dane: bytes) -> str:
    """MD5 jako Base64 — ``HashValue`` części i nagłówek ``Content-MD5``
    żądania Put Blob. MD5 jest tu wymogiem protokołu bramki, nie
    wyborem programu."""
    return base64.b64encode(hashlib.md5(dane).digest()).decode("ascii")


def szyfruj_paczke(
    xml: bytes, srodowisko: str, nazwa_pliku: str, *, dzisiaj: date | None = None
) -> PaczkaZaszyfrowana:
    """Pełny pipeline: ZIP -> AES-256-CBC -> RSA klucza AES.

    Nazwa wpisu w archiwum i nazwa w metadanych to TA SAMA nazwa
    (`nazwa_wpisu`); MF zapisuje ją w metadanych dokumentu, a bramka
    liczy z niej nazwy części. Odmowa, gdy zaszyfrowane archiwum przekroczy
    limit jednej części — program nie dzieli paczek (patrz limit wyżej)."""
    wpis = czysta_nazwa_pliku(nazwa_pliku)
    klucz_aes = os.urandom(_ROZMIAR_KLUCZA_AES)
    iv = os.urandom(_ROZMIAR_IV)
    archiwum = zip_xml(xml, wpis)
    zaszyfrowane = aes_szyfruj(archiwum, klucz_aes, iv)
    if len(zaszyfrowane) > LIMIT_CZESCI_BAJTY:
        raise VatJpkError(
            f"Zaszyfrowane archiwum JPK ma {len(zaszyfrowane)} B — ponad "
            f"limit jednej części bramki ({LIMIT_CZESCI_BAJTY} B). Program "
            "nie dzieli paczek na części; deklarację o tak dużej ewidencji "
            "najpierw skoryguj albo podziel okres rozliczeniowy.", kod="jpk.szyfrowanie.limit_czesci"
        )
    return PaczkaZaszyfrowana(
        zaszyfrowane=zaszyfrowane,
        klucz_aes=klucz_aes,
        iv=iv,
        klucz_aes_zaszyfrowany=rsa_zaszyfruj(certyfikat_mf(srodowisko, dzisiaj=dzisiaj), klucz_aes),
        nazwa_wpisu=wpis,
    )


def _sprawdz_dlugosci(klucz: bytes, iv: bytes) -> None:
    if len(klucz) != _ROZMIAR_KLUCZA_AES:
        raise VatJpkError(
            f"Klucz AES ma {len(klucz)} B, a bramka wymaga 32 B "
            "(AES-256).",
            kod="jpk.szyfrowanie.dlugosc_klucza",
        )
    if len(iv) != _ROZMIAR_IV:
        raise VatJpkError(
            f"IV ma {len(iv)} B, a bramka wymaga 16 B (blok AES).",
            kod="jpk.szyfrowanie.dlugosc_iv",
        )
