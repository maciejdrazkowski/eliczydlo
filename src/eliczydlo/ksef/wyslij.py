"""Wysyłka faktury FA(3) do KSeF przez sesję interaktywną (online):
szyfrowanie AES-256-CBC + RSA-OAEP-SHA256 kluczem publicznym MF, wysyłka,
zamknięcie sesji, polling statusu, odbiór numeru KSeF i UPO.

Mechanizm sprawdzony na środowisku testowym KSeF (`api-test.ksef.mf.gov.pl`); ten sam
łańcuch służy narzędziu danych testowych `scripts/ksef_testdata.py`.
"""

from __future__ import annotations

import base64
import os
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509 import load_der_x509_certificate

from eliczydlo.bledy import KsefError

from eliczydlo.ksef import ponawianie
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef.auth import SesjaKSeF

_HTTP_TIMEOUT_S = 30.0
_POLL_PROBY = 30
_POLL_ODSTEP_S = 3.0

#: Statusy FAKTURY z `SessionInvoiceStatusResponse` (OpenAPI KSeF), przy których
#: KSeF mówi wprost, że faktury nie przyjął, więc nie ma jej w rejestrze. Każdy
#: inny kod ≥ 400 zostawia próbę otwartą: 440 to duplikat (`originalKsefNumber`,
#: faktura mogła wejść wcześniej), 405 i 550 to przerwanie przetwarzania, 500 to
#: nieznany błąd, 435 to błąd odszyfrowania po naszej stronie. Dodanie kodu tutaj
#: musi mieć powód, że faktura nie wchodzi do KSeF.
_KODY_ODMOWY_FAKTURY = frozenset({410, 415, 430, 450})


def nr_ksef_z_sesji(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    session_ref: str,
    conn: sqlite3.Connection | None,
    *,
    skrot_xml: str,
    przy_bledzie_http: bool = False,
) -> str | None:
    """Numer KSeF faktury z listy faktur sesji, dopasowany po skrócie XML (`invoiceHash`).

    `None`, gdy KSeF jeszcze go nie podał albo gdy pasuje więcej niż jeden numer. Program nie wybiera wtedy
    numeru z listy: kolejność pozycji nic nie dowodzi. Odpowiedź błędna (≥ 400) to nie brak numeru: przy
    `przy_bledzie_http` rzuca `KsefError` z kodem HTTP, a bez tego zwraca `None`, bo wysyłka jest już po stronie
    KSeF i wyjątek zostawiłby próbę bez śladu w bazie.
    Odczyt bez zapisu: wysyłka po zamknięciu sesji i wznowienie planu pytają KSeF tą samą drogą."""
    r = ponawianie.wywolaj_z_ponowieniem(
        lambda: http.get(
            f"{base_url}/sessions/{session_ref}/invoices", headers=sesja.naglowek_autoryzacji
        ),
        metoda="GET",
        sciezka="/sessions/{referenceNumber}/invoices",
        wyjatek=_blad_wyslij,
        conn=conn,
    )
    if r.status_code >= 400:
        if przy_bledzie_http:
            raise KsefError(
                f"KSeF nie zwrócił listy faktur sesji ({r.status_code}), więc numeru nie da się ustalić. "
                "Faktura zostaje wysłana bez numeru.",
                kod="ksef.lista_sesji",
            )
        return None
    faktury = r.json()
    lista = faktury.get("invoices") if isinstance(faktury, dict) else faktury
    numery = list(
        dict.fromkeys(
            str(pozycja["ksefNumber"])
            for pozycja in (lista or [])
            if pozycja.get("invoiceHash") == skrot_xml and pozycja.get("ksefNumber")
        )
    )
    return numery[0] if len(numery) == 1 else None


def _blad_wyslij(_odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    return KsefError(komunikat, kod="ksef.wyslij")


@dataclass(frozen=True)
class WynikWysylki:
    session_ref: str
    nr_ksef: str | None
    upo_ref: str | None
    upo_xml: bytes | None
    status_kod: int | None
    status_opis: str | None
    #: KSeF powiedział WPROST „nie" o tej fakturze. To trzeci koniec
    #: wysyłki, osobny od „przyjęto" i od „nie wiadomo" — i jedyny, po
    #: którym wolno cokolwiek robić dalej bez pytania KSeF o stan.
    odrzucona: bool = False
    #: Powód odmowy dosłownie tak, jak podał KSeF. Własne streszczenie
    #: cudzej odmowy jest bezużyteczne dokładnie wtedy, gdy trzeba ją
    #: zrozumieć.
    powod_odrzucenia: str | None = None

    @property
    def przyjeta(self) -> bool:
        return self.nr_ksef is not None


def _wpis_faktury_z_sesji(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    session_ref: str,
    conn: sqlite3.Connection | None,
) -> dict[str, Any] | None:
    """Wpis pierwszej faktury sesji (status, numer KSeF) albo `None`, gdy KSeF nie odpowiada
    albo nie ma w sesji żadnego wpisu."""
    try:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/sessions/{session_ref}/invoices",
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="GET",
            sciezka="/sessions/{referenceNumber}/invoices",
            conn=conn,
        )
    except httpx.HTTPError:
        return None
    if r.status_code >= 400:
        return None

    dane = r.json()
    lista = dane.get("invoices") if isinstance(dane, dict) else dane
    if not lista:
        return None
    wpis: dict[str, Any] = lista[0]
    return wpis


def _oryginal_duplikatu(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    session_ref: str,
    conn: sqlite3.Connection | None = None,
) -> str | None:
    """Numer KSeF faktury, którą KSeF uznał za duplikat (kod 440, `status.extensions.originalKsefNumber`),
    albo `None`.

    Numer nie rozstrzyga próby: to, czy wskazana faktura jest TĄ SAMĄ, widać dopiero w aplikacji KSeF,
    więc program podaje go człowiekowi jako propozycję (patrz komunikat w `wyslij_fakture`)."""
    wpis = _wpis_faktury_z_sesji(http, base_url, sesja, session_ref, conn)
    if wpis is None or wpis.get("ksefNumber"):
        return None
    status = wpis.get("status") or {}
    if status.get("code") != 440:
        return None
    oryginal = (status.get("extensions") or {}).get("originalKsefNumber")
    return str(oryginal).strip() if oryginal else None


def _powod_odrzucenia_faktury(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    session_ref: str,
    conn: sqlite3.Connection | None = None,
) -> str | None:
    """Powód odmowy dla konkretnej faktury albo `None`, gdy KSeF nic o
    niej nie mówi.

    `None` NIE znaczy „nie odrzucono" — znaczy „nie wiadomo", i po nim
    jedyną poprawną reakcją jest zostawienie próby otwartej. Zwracanie
    tu domyślnego „odrzucona" przy niedostępnym API byłoby zaproszeniem
    do ponownej wysyłki faktury, która w KSeF już jest."""
    wpis = _wpis_faktury_z_sesji(http, base_url, sesja, session_ref, conn)
    if wpis is None:
        return None
    if wpis.get("ksefNumber"):
        # Faktura MA numer KSeF — sesja mogła paść z innego powodu, ale
        # ta faktura nie jest odrzucona.
        return None

    status = wpis.get("status") or {}
    kod = status.get("code")
    opis = status.get("description")
    szczegoly = status.get("details")
    if not isinstance(kod, int) or kod not in _KODY_ODMOWY_FAKTURY:
        return None

    czesci = [f"KSeF {kod}"]
    if opis:
        czesci.append(str(opis))
    if szczegoly:
        czesci.append(
            "; ".join(str(s) for s in szczegoly)
            if isinstance(szczegoly, list)
            else str(szczegoly)
        )
    return " — ".join(czesci)


def _pobierz_klucz_symetryczny_mf(
    http: httpx.Client, base_url: str, conn: sqlite3.Connection | None = None
) -> RSAPublicKey:
    """Certyfikat MF do szyfrowania klucza symetrycznego sesji —
    wybrany wg zalecenia dokumentacji: `usage=SymmetricKeyEncryption`,
    najpóźniejszy `validFrom`. Zwraca jawnie `RSAPublicKey` (nie ogólny
    `PublicKeyTypes`) — RSA-OAEP niżej wymaga akurat tego typu, a
    zawężenie tu, w jednym miejscu, jest jednocześnie poprawką typów
    (`cert.public_key` zwraca unię wielu typów kluczy) i realnym
    zabezpieczeniem: certyfikat MF z nie-RSA kluczem publicznym byłby
    cichym błędem szyfrowania gdzie indziej, tu jest czytelnym wyjątkiem."""
    r = ponawianie.wywolaj_z_ponowieniem(
        lambda: http.get(f"{base_url}/security/public-key-certificates"),
        metoda="GET",
        sciezka="/security/public-key-certificates",
        wyjatek=_blad_wyslij,
        conn=conn,
    )
    r.raise_for_status()
    kandydaci = [c for c in r.json() if "SymmetricKeyEncryption" in c.get("usage", [])]
    if not kandydaci:
        raise KsefError("Brak certyfikatu MF dla usage=SymmetricKeyEncryption", kod="ksef.wyslij")
    wybrany = max(kandydaci, key=lambda c: c["validFrom"])
    cert_der = base64.b64decode(wybrany["certificate"])
    cert = load_der_x509_certificate(cert_der)
    klucz = cert.public_key()
    if not isinstance(klucz, RSAPublicKey):
        raise KsefError(
            f"Certyfikat MF (usage=SymmetricKeyEncryption) ma nieoczekiwany typ "
            f"klucza publicznego ({type(klucz).__name__}) — oczekiwano RSA.", kod="ksef.wyslij")
    return klucz


def wyslij_fakture(
    base_url: str,
    sesja: SesjaKSeF,
    faktura_xml: bytes,
    client: httpx.Client | None = None,
    conn: sqlite3.Connection | None = None,
    *,
    przed_wyslaniem: Callable[[str], None],
) -> WynikWysylki:
    """Pełny łańcuch: klucz MF -> szyfrowanie AES -> otwarcie sesji
    online -> wysyłka faktury -> zamknięcie sesji -> polling statusu ->
    numer KSeF -> UPO.

    Zwraca `WynikWysylki` nawet gdy `nr_ksef`/`upo_xml` wyszły puste
    (np. UPO jeszcze nieopublikowane w chwili odpytania) —
    `wynik.przyjeta` mówi wprost, czy faktura ma już numer KSeF.
    Podnosi `KsefError` (kod `ksef.wyslij`) tylko dla twardych odrzuceń API (4xx/5xx
    na krytycznych krokach, sesja zakończona niepowodzeniem, timeout
    pollingu).

    Wysyłanie faktury jest jedynym żądaniem, które przy HTTP 429 nie czeka
    i nie jest ponawiane (patrz komentarz przy tym POST-cie). Pozostałe
    kroki czekają wg `Retry-After`; `conn` służy im wyłącznie do wpisu
    w dzienniku zdarzeń o każdym czekaniu."""
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        klucz_publiczny_mf = _pobierz_klucz_symetryczny_mf(http, base_url, conn)
        # NOOP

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

        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/sessions/online",
                json={
                    "formCode": {"systemCode": "FA (3)", "schemaVersion": "1-0E", "value": "FA"},
                    "encryption": {
                        "encryptedSymmetricKey": base64.b64encode(encrypted_symmetric_key).decode(),
                        "initializationVector": base64.b64encode(aes_iv).decode(),
                    },
                },
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/sessions/online",
            wyjatek=_blad_wyslij,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(f"/sessions/online odrzucone ({r.status_code}): {r.text}", kod="ksef.wyslij")
        session_ref = r.json()["referenceNumber"]

        szyfr_algorytm = algorithms.AES(aes_key)
        # `block_size` odczytany z INSTANCJI, nie z klasy `algorithms.AES`
        # wprost — na poziomie klasy to deskryptor `property` (typ z
        # ABC `BlockCipherAlgorithm`), nie `int`; na instancji zwraca
        # faktyczną wartość (128) poprawnie otypowaną.
        padder = padding.PKCS7(szyfr_algorytm.block_size).padder()
        faktura_wypelniona = padder.update(faktura_xml) + padder.finalize()
        szyfrator = Cipher(szyfr_algorytm, modes.CBC(aes_iv)).encryptor()
        faktura_zaszyfrowana = szyfrator.update(faktura_wypelniona) + szyfrator.finalize()

        invoice_hash = base64.b64encode(sha256(faktura_xml).digest()).decode()
        encrypted_hash = base64.b64encode(sha256(faktura_zaszyfrowana).digest()).decode()

        # Od tej chwili żądanie z treścią może dojść do KSeF. Wołający zapisuje to w bazie PRZED POST-em faktury,
        # bo wyjątek po sesji otwartej w KSeF nie może zostawić próby, o której baza nie wie.
        przed_wyslaniem(session_ref)

        # Jedyny POST idący do KSeF wprost, nie przez
        # `ponawianie.wywolaj_z_ponowieniem`: wysłanie faktury nie jest
        # wywołaniem bezpiecznym. Odpowiedź 429 (także z `Retry-After`)
        # kończy wysyłkę jak każde inne odrzucenie: wyjątek zostawia próbę
        # otwartą, a stan po stronie KSeF rozstrzyga `ksef.rozstrzygnij`.
        # Ponowienie z tego miejsca dałoby w rejestrze krajowym duplikat.
        r = http.post(
            f"{base_url}/sessions/online/{session_ref}/invoices",
            json={
                "invoiceHash": invoice_hash,
                "invoiceSize": len(faktura_xml),
                "encryptedInvoiceHash": encrypted_hash,
                "encryptedInvoiceSize": len(faktura_zaszyfrowana),
                "encryptedInvoiceContent": base64.b64encode(faktura_zaszyfrowana).decode(),
            },
            headers=sesja.naglowek_autoryzacji,
        )
        if r.status_code >= 400:
            raise KsefError(f"Wysyłka faktury odrzucona ({r.status_code}): {r.text}", kod="ksef.wyslij")

        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/sessions/online/{session_ref}/close",
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/sessions/online/{referenceNumber}/close",
            wyjatek=_blad_wyslij,
            conn=conn,
        )
        if r.status_code >= 400:
            raise KsefError(f"Zamknięcie sesji nieudane ({r.status_code}): {r.text}", kod="ksef.wyslij")

        status_kod: int | None = None
        status_opis: str | None = None
        for _ in range(_POLL_PROBY):
            r = ponawianie.wywolaj_z_ponowieniem(
                lambda: http.get(
                    f"{base_url}/sessions/{session_ref}", headers=sesja.naglowek_autoryzacji
                ),
                metoda="GET",
                sciezka="/sessions/{referenceNumber}",
                wyjatek=_blad_wyslij,
                conn=conn,
            )
            if r.status_code < 400:
                dane = r.json()
                status_kod = dane.get("status", {}).get("code")
                status_opis = dane.get("status", {}).get("description")
                if status_kod == 200:
                    break
                if isinstance(status_kod, int) and status_kod >= 400:
                    # Sesja zakończona niepowodzeniem znaczy dwie różne
                    # rzeczy i trzeba je rozdzielić. Jeżeli KSeF podaje
                    # status TEJ faktury i jest on odmowny — mamy twarde
                    # „nie" i wolno je zapisać. Jeżeli nie podaje nic o
                    # fakturze (padła sama sesja, uwierzytelnienie,
                    # transport), to jest „nie wiadomo": faktura mogła
                    # wejść, a ponowna wysyłka dałaby duplikat w
                    # rejestrze krajowym. Wątpliwość kończy się wyjątkiem
                    # i otwartą próbą, nigdy uznaniem, że nie doszło.
                    powod = _powod_odrzucenia_faktury(
                        http, base_url, sesja, session_ref, conn
                    )
                    if powod is None:
                        oryginal = _oryginal_duplikatu(
                            http, base_url, sesja, session_ref, conn
                        )
                        if oryginal is not None:
                            raise KsefError(
                                "KSeF uznał fakturę za duplikat (kod 440): w KSeF jest już faktura o numerze "
                                f"{oryginal}. Próba zostaje otwarta. Sama odpowiedź nie mówi, czy to Twoja "
                                "faktura, więc program nie rozstrzyga jej sam.\n"
                                "CO ZROBIĆ: otwórz w aplikacji KSeF fakturę o numerze "
                                f"{oryginal} i porównaj ją z tą, którą wysyłałeś. Jeśli to ta sama faktura, "
                                "była przyjęta: znajdź id próby (`ksef proby`) i zapisz to poleceniem "
                                f"`ksef rozstrzygnij-recznie --proba ID --doszla --nr-ksef {oryginal} "
                                "--potwierdzam --uzasadnienie \"...\"`. Jeśli to inna faktura o tym samym "
                                "numerze, numer jest zajęty przez cudzy dokument: nie rozstrzygaj jej jako doszłej, "
                                "tylko zamknij próbę poleceniem `ksef odrzuc-numer-zajety --proba ID --potwierdzam "
                                "--uzasadnienie \"...\"` i wystaw fakturę zastępczą z nowym numerem.",
                                kod=ksef_proba.KOD_DUPLIKATU_W_KSEF)
                        raise KsefError(
                            f"Sesja KSeF zakończona niepowodzeniem: {dane}", kod="ksef.wyslij")
                    return WynikWysylki(
                        session_ref=session_ref,
                        nr_ksef=None,
                        upo_ref=None,
                        upo_xml=None,
                        status_kod=status_kod,
                        status_opis=status_opis,
                        odrzucona=True,
                        powod_odrzucenia=powod,
                    )
            time.sleep(_POLL_ODSTEP_S)
        else:
            raise KsefError(
                f"Przekroczono limit czasu pollingu statusu sesji ({_POLL_PROBY} prób "
                f"co {_POLL_ODSTEP_S}s)", kod="ksef.wyslij")

        nr_ksef = nr_ksef_z_sesji(http, base_url, sesja, session_ref, conn, skrot_xml=invoice_hash)

        upo_ref: str | None = None
        upo_xml: bytes | None = None
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/sessions/{session_ref}", headers=sesja.naglowek_autoryzacji
            ),
            metoda="GET",
            sciezka="/sessions/{referenceNumber}",
            wyjatek=_blad_wyslij,
            conn=conn,
        )
        if r.status_code < 400:
            strony = (r.json().get("upo") or {}).get("pages") or []
            if strony:
                upo_ref = strony[0].get("referenceNumber")
        if upo_ref:
            r = ponawianie.wywolaj_z_ponowieniem(
                lambda: http.get(
                    f"{base_url}/sessions/{session_ref}/upo/{upo_ref}",
                    headers=sesja.naglowek_autoryzacji,
                ),
                metoda="GET",
                sciezka="/sessions/{referenceNumber}/upo/{upoReferenceNumber}",
                wyjatek=_blad_wyslij,
                conn=conn,
            )
            if r.status_code < 400:
                upo_xml = r.content

        return WynikWysylki(
            session_ref=session_ref,
            nr_ksef=nr_ksef,
            upo_ref=upo_ref,
            upo_xml=upo_xml,
            status_kod=status_kod,
            status_opis=status_opis,
        )
    finally:
        if wlasny_klient:
            http.close()
