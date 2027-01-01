"""Weryfikacja certyfikatu przy wysyłce faktury (`uslugi.mail._polacz`) — bez sieci i bez poczty.

Dwa rodzaje testów:
- atrapa `smtplib` zapisuje kontekst TLS, z jakim program buduje połączenie w trybie
  `ssl` i `starttls`; kontekst musi weryfikować certyfikat i nazwę serwera;
- atrapa serwera to gniazdo na 127.0.0.1 z samopodpisanym certyfikatem. Klient go nie
  ufa, więc uzgadnianie TLS kończy się odmową, zanim pójdzie AUTH z hasłem i treścią
  faktury. Żadna wiadomość nie wychodzi.
"""

from __future__ import annotations

import base64
import ipaddress
import socket
import ssl
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import mail as uslugi_mail
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

HASLO = "SEKRET-SMTP-123"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def _trasa_bezposrednia(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_polacz` wybiera trasę z `HTTPS_PROXY` w `os.environ`, a testy tego pliku mierzą połączenie
    bezpośrednie z atrapą. Zmienna zostawiona przez inny test nie może tu przekierować połączenia, więc
    jest usuwana. Test proxy ustawia ją sam, już po tym fixturze, i jego wartość zwycięża."""
    monkeypatch.setenv("HTTPS_PROXY", "-")
    monkeypatch.delenv("HTTPS_PROXY")


def _cfg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    bezpieczenstwo: str,
    host: str = "smtp.test.example",
    port: int = 587,
) -> Konfiguracja:
    kredy = tmp_path / "creds"
    kredy.mkdir(exist_ok=True)
    (kredy / f"{NIP_TESTOWY}.haslo_smtp").write_bytes(HASLO.encode("utf-8"))
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(kredy))
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sekrety": {"zrodlo": "systemd-credentials"},
            "mail": {
                "host": host,
                "port": port,
                "nadawca": "firma@test.example",
                "uzytkownik": "firma@test.example",
                "bezpieczenstwo": bezpieczenstwo,
            },
        },
    )


def _dodaj_fakture(conn: sqlite3.Connection, tmp_path: Path) -> int:
    (tmp_path / "faktura.xml").write_bytes(b"<FA3>oryginal</FA3>")
    (tmp_path / "faktura.pdf").write_bytes(b"%PDF-1.4 wizualizacja")
    id_faktury = conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status, nr_ksef,
             sciezka_xml, sciezka_pdf)
        VALUES ('FV/2026/2', 2026, 2, '2026-12-07', '2222222222', 'Nabywca Sp. z o.o.',
                'ul. Testowa 1', '1000.00', '230.00', '1230.00', 'przyjeta',
                '62850123-20261207-01234567890123456', ?, ?)
        """,
        (str(tmp_path / "faktura.xml"), str(tmp_path / "faktura.pdf")),
    ).lastrowid
    conn.commit()
    assert id_faktury is not None
    return int(id_faktury)


class _Atrapa:
    """Połączenie SMTP zastępcze: zapisuje kontekst i listy, nie łączy się z niczym."""

    def __init__(self, zapis: list[tuple[str, ssl.SSLContext | None]], wyslane: list[object]) -> None:
        self._zapis = zapis
        self._wyslane = wyslane

    def ehlo(self, nazwa: str = "") -> tuple[int, bytes]:
        return (250, b"ok")

    def starttls(self, *, context: ssl.SSLContext | None = None) -> tuple[int, bytes]:
        self._zapis.append(("starttls", context))
        return (220, b"ok")

    def login(self, user: str, password: str) -> tuple[int, bytes]:
        return (235, b"ok")

    def send_message(self, msg: object) -> dict[str, object]:
        self._wyslane.append(msg)
        return {}

    def quit(self) -> tuple[int, bytes]:
        return (221, b"bye")

    def close(self) -> None:
        return None


def _zamien_smtp(
    monkeypatch: pytest.MonkeyPatch,
    zapis: list[tuple[str, ssl.SSLContext | None]],
    wyslane: list[object],
) -> None:
    def fabryka_ssl(host: str, port: int, timeout: float | None = None, context: ssl.SSLContext | None = None):
        zapis.append(("ssl", context))
        return _Atrapa(zapis, wyslane)

    def fabryka_zwykla(host: str, port: int, timeout: float | None = None):
        return _Atrapa(zapis, wyslane)

    monkeypatch.setattr(uslugi_mail.smtplib, "SMTP_SSL", fabryka_ssl)
    monkeypatch.setattr(uslugi_mail.smtplib, "SMTP", fabryka_zwykla)


@pytest.mark.parametrize("bezpieczenstwo", ["ssl", "starttls"])
def test_wysylka_buduje_polaczenie_z_weryfikacja_certyfikatu(
    bezpieczenstwo: str, conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Atrapa smtplib przechwytuje kontekst. W trybie `ssl` przekazany do SMTP_SSL, w `starttls`
    do STARTTLS. Oba mają `verify_mode == CERT_REQUIRED` i `check_hostname True`.
    Bez poprawki kontekst to None i smtplib bierze nieweryfikowany, więc test jest czerwony."""
    cfg = _cfg(tmp_path, monkeypatch, bezpieczenstwo=bezpieczenstwo)
    id_faktury = _dodaj_fakture(conn, tmp_path)
    zapis: list[tuple[str, ssl.SSLContext | None]] = []
    wyslane: list[object] = []
    _zamien_smtp(monkeypatch, zapis, wyslane)

    uslugi_mail.wyslij_fakture(
        cfg,
        conn,
        faktura_id=id_faktury,
        odbiorcy=("biuro@ksiegowa.example",),
        kontekst=kontekst_testowy("test TLS"),
    )

    assert len(wyslane) == 1
    assert len(zapis) == 1
    tryb, kontekst = zapis[0]
    assert tryb == ("ssl" if bezpieczenstwo == "ssl" else "starttls")
    assert kontekst is not None
    assert kontekst.verify_mode == ssl.CERT_REQUIRED
    assert kontekst.check_hostname is True


def _samopodpisany(katalog: Path) -> tuple[Path, Path]:
    """Samopodpisany certyfikat dla 127.0.0.1. Zaufanie do niego nie istnieje, więc klient ma go odrzucić."""
    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "atrapa.test.example")])
    teraz = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(teraz - timedelta(days=1))
        .not_valid_after(teraz + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False
        )
        .sign(klucz, hashes.SHA256())
    )
    sciezka_cert = katalog / "atrapa.pem"
    sciezka_klucz = katalog / "atrapa.key"
    sciezka_cert.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    sciezka_klucz.write_bytes(
        klucz.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return sciezka_cert, sciezka_klucz


def _linia(gniazdo: socket.socket) -> str:
    bufor = b""
    while not bufor.endswith(b"\n"):
        porcja = gniazdo.recv(1)
        if not porcja:
            break
        bufor += porcja
    return bufor.decode("ascii", "replace").strip()


def _naglowki(gniazdo: socket.socket) -> str:
    bufor = b""
    while not bufor.endswith(b"\r\n\r\n"):
        porcja = gniazdo.recv(1)
        if not porcja or len(bufor) > 8192:
            break
        bufor += porcja
    return bufor.decode("ascii", "replace")


class AtrapaSerwera:
    """Serwer SMTP-atrapa na 127.0.0.1. Nie przyjmuje poczty: liczy tylko, czy klient
    dokończył uzgadnianie TLS i jakie polecenia wysłał przed nim."""

    def __init__(self, tryb: str, cert: Path, klucz: Path, *, przez_proxy: bool = False) -> None:
        self._tryb = tryb
        self._przez_proxy = przez_proxy
        self.naglowki = ""
        self._kontekst = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._kontekst.load_cert_chain(cert, klucz)
        self._gniazdo = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._gniazdo.bind(("127.0.0.1", 0))
        self._gniazdo.listen(1)
        self._gniazdo.settimeout(10)
        self.port: int = self._gniazdo.getsockname()[1]
        self.uzgodniono_tls = False
        self.polecenia: list[str] = []
        self._watek = threading.Thread(target=self._obsluz, daemon=True)

    def start(self) -> None:
        self._watek.start()

    def zamknij(self) -> None:
        self._gniazdo.close()
        self._watek.join(timeout=10)

    def _obsluz(self) -> None:
        try:
            polaczenie, _ = self._gniazdo.accept()
        except OSError:
            return
        with polaczenie:
            polaczenie.settimeout(5)
            try:
                if self._przez_proxy:
                    self.naglowki = _naglowki(polaczenie)
                    polaczenie.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                if self._tryb == "ssl":
                    self._tls(polaczenie)
                else:
                    self._starttls(polaczenie)
            except OSError:
                # Odrzucony certyfikat to wyjątek po stronie serwera (alert TLS). To oczekiwany wynik.
                return

    def _tls(self, polaczenie: socket.socket) -> None:
        with self._kontekst.wrap_socket(polaczenie, server_side=True) as tls:
            self.uzgodniono_tls = True
            tls.sendall(b"220 atrapa\r\n")

    def _starttls(self, polaczenie: socket.socket) -> None:
        polaczenie.sendall(b"220 atrapa\r\n")
        self.polecenia.append(_linia(polaczenie))
        polaczenie.sendall(b"250-atrapa\r\n250 STARTTLS\r\n")
        self.polecenia.append(_linia(polaczenie))
        polaczenie.sendall(b"220 gotowe do TLS\r\n")
        with self._kontekst.wrap_socket(polaczenie, server_side=True) as tls:
            self.uzgodniono_tls = True
            tls.sendall(b"220 atrapa po TLS\r\n")


@pytest.mark.parametrize("bezpieczenstwo", ["ssl", "starttls"])
def test_bledny_certyfikat_odmawia_przed_loginem(
    bezpieczenstwo: str, conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Serwer z samopodpisanym certyfikatem: wysyłka kończy się FakturyError (przyczyna to błąd
    weryfikacji TLS), a serwer nigdy nie dostaje AUTH ani treści listu. Bez poprawki uzgadnianie
    przechodzi z nieweryfikowanym kontekstem i test jest czerwony na `uzgodniono_tls`."""
    cert, klucz = _samopodpisany(tmp_path)
    atrapa = AtrapaSerwera(bezpieczenstwo, cert, klucz)
    atrapa.start()
    try:
        cfg = _cfg(tmp_path, monkeypatch, bezpieczenstwo=bezpieczenstwo, host="127.0.0.1", port=atrapa.port)
        id_faktury = _dodaj_fakture(conn, tmp_path)
        with pytest.raises(FakturyError) as blad:
            uslugi_mail.wyslij_fakture(
                cfg,
                conn,
                faktura_id=id_faktury,
                odbiorcy=("biuro@ksiegowa.example",),
                kontekst=kontekst_testowy("test TLS odmowa"),
                timeout=5.0,
            )
    finally:
        atrapa.zamknij()

    assert isinstance(blad.value.__cause__, ssl.SSLError)
    assert not atrapa.uzgodniono_tls
    assert not any(polecenie.upper().startswith(("AUTH", "MAIL")) for polecenie in atrapa.polecenia)


@pytest.mark.parametrize("bezpieczenstwo", ["ssl", "starttls"])
def test_wysylka_przez_proxy_tunelem_connect_odmawia_zlego_certyfikatu(
    bezpieczenstwo: str, conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Przy `HTTPS_PROXY` `_polacz` wybiera klasę z tunelem CONNECT (`_SMTPPrzezProxy` albo
    `_SMTPSSLPrzezProxy`), więc pierwsze, co idzie do proxy, to CONNECT z Proxy-Authorization.
    Hasło w URL jest zakodowane procentowo (`ta%3Ajne%40has%2Flo` to `ta:jne@has/lo`) i musi
    trafić do nagłówka odkodowane. Atrapa proxy odpowiada 200 i dalej jest serwerem z samopodpisanym
    certyfikatem: klient ma go odrzucić przed AUTH. Czerwone bez wyboru klasy (wtedy pierwszym
    poleceniem byłby EHLO wprost, bez CONNECT) i bez `unquote` w `_tunel` (nagłówek nie odkodowałby
    się do `eliczydlo:ta:jne@has/lo`)."""
    cert, klucz = _samopodpisany(tmp_path)
    atrapa = AtrapaSerwera(bezpieczenstwo, cert, klucz, przez_proxy=True)
    atrapa.start()
    monkeypatch.setenv("HTTPS_PROXY", f"http://eliczydlo:ta%3Ajne%40has%2Flo@127.0.0.1:{atrapa.port}")
    try:
        cfg = _cfg(
            tmp_path, monkeypatch, bezpieczenstwo=bezpieczenstwo, host="smtp.test.example", port=atrapa.port
        )
        id_faktury = _dodaj_fakture(conn, tmp_path)
        with pytest.raises(FakturyError) as blad:
            uslugi_mail.wyslij_fakture(
                cfg,
                conn,
                faktura_id=id_faktury,
                odbiorcy=("biuro@ksiegowa.example",),
                kontekst=kontekst_testowy("test TLS przez proxy"),
                timeout=5.0,
            )
    finally:
        atrapa.zamknij()

    assert isinstance(blad.value.__cause__, ssl.SSLError)
    assert not atrapa.uzgodniono_tls
    assert not any(polecenie.upper().startswith(("AUTH", "MAIL")) for polecenie in atrapa.polecenia)
    linie = atrapa.naglowki.splitlines()
    assert linie[0] == f"CONNECT smtp.test.example:{atrapa.port} HTTP/1.1"
    autoryzacja = [linia for linia in linie if linia.startswith("Proxy-Authorization: Basic ")]
    assert len(autoryzacja) == 1
    zakodowane = autoryzacja[0].removeprefix("Proxy-Authorization: Basic ")
    assert base64.b64decode(zakodowane) == b"eliczydlo:ta:jne@has/lo"


@pytest.mark.parametrize(("status", "przechodzi"), [("200 OK", True), ("403 Forbidden", False)])
def test_poczta_przez_proxy_laczy_sie_tunelem_connect(status, przechodzi):
    """Na serwerze jedyną drogą na zewnątrz jest proxy, więc SMTP idzie przez CONNECT z hasłem proxy."""
    zadania: list[str] = []
    with socket.create_server(("127.0.0.1", 0)) as serwer:
        port = serwer.getsockname()[1]

        def proxy() -> None:
            polaczenie, _ = serwer.accept()
            with polaczenie:
                dane = b""
                while not dane.endswith(b"\r\n\r\n"):
                    dane += polaczenie.recv(1024)
                zadania.append(dane.decode())
                polaczenie.sendall(f"HTTP/1.1 {status}\r\n\r\n220 poczta\r\n".encode())

        watek = threading.Thread(target=proxy)
        watek.start()
        adres = f"http://eliczydlo:tajne@127.0.0.1:{port}"
        if przechodzi:
            with uslugi_mail._tunel(adres, "smtp.poczta.example", 587, 5) as gniazdo:
                assert gniazdo.recv(100) == b"220 poczta\r\n"
        else:
            with pytest.raises(OSError, match="smtp.poczta.example:587"):
                uslugi_mail._tunel(adres, "smtp.poczta.example", 587, 5)
        watek.join(5)
    assert zadania[0].startswith("CONNECT smtp.poczta.example:587 HTTP/1.1\r\n")
    # base64("eliczydlo:tajne")
    assert "Proxy-Authorization: Basic ZWxpY3p5ZGxvOnRham5l\r\n" in zadania[0]
