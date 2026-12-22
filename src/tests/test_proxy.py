"""Proxy wyjścia `eliczydlo.proxy`.

Każdy test stawia prawdziwy serwer proxy na 127.0.0.1 (port losowy) i rozmawia z nim surowym
gniazdem, tak jak `httpx` i `rclone`.
DNS i połączenie wychodzące są podstawione: resolver zwraca adres z testu, a „połączenie z
celem” trafia do lokalnego serwera echa. Sieć zewnętrzna nie jest dotykana.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.proxy import __main__ as proxy_main
from eliczydlo.proxy.serwer import ListaDomen, Proxy, adres_publiczny, wczytaj_liste_domen

HASLO = "p@ss:wo rd%"
DOMENY = wczytaj_liste_domen("api-test.ksef.mf.gov.pl\nwykazpodatnikowvat.mf.gov.pl\n")
DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _auth(uzytkownik: str = "eliczydlo", haslo: str = HASLO) -> bytes:
    return b"Proxy-Authorization: Basic " + base64.b64encode(f"{uzytkownik}:{haslo}".encode()) + b"\r\n"


async def _rozmowa(
    zadanie: bytes,
    *,
    adresy: list[str] | None = None,
    wyslij_po: bytes = b"",
    domeny: ListaDomen = DOMENY,
) -> tuple[bytes, list[tuple[str, int]]]:
    """Odpowiedź proxy na `zadanie` (+ echo `wyslij_po` przez tunel) i lista połączeń do celu."""
    proby: list[tuple[str, int]] = []

    async def echo(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        w.write(b"ECHO:" + await r.read(100))
        await w.drain()
        w.close()

    serwer_echa = await asyncio.start_server(echo, "127.0.0.1", 0)
    port_echa = serwer_echa.sockets[0].getsockname()[1]

    async def resolver(_host: str, _port: int) -> list[str]:
        return adresy if adresy is not None else ["93.184.216.34"]

    async def polacz(ip: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        proby.append((ip, port))
        return await asyncio.open_connection("127.0.0.1", port_echa)

    proxy = Proxy(domeny, HASLO, resolver=resolver, polacz=polacz)
    serwer = await proxy.uruchom(socket.create_server(("127.0.0.1", 0)))
    port = serwer.sockets[0].getsockname()[1]
    try:
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(zadanie)
        await w.drain()
        odpowiedz = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
        if wyslij_po and odpowiedz.startswith(b"HTTP/1.1 200"):
            w.write(wyslij_po)
            await w.drain()
            odpowiedz += await asyncio.wait_for(r.read(100), 5)
        w.close()
    finally:
        serwer.close()
        serwer_echa.close()
    return odpowiedz, proby


def _connect(cel: str, *naglowki: bytes) -> bytes:
    return f"CONNECT {cel} HTTP/1.1\r\nHost: {cel}\r\n".encode() + b"".join(naglowki) + b"\r\n"


def test_dozwolona_domena_z_haslem_przechodzi_tunelem():
    odpowiedz, proby = asyncio.run(
        _rozmowa(_connect("api-test.ksef.mf.gov.pl:443", _auth()), wyslij_po=b"tls-hello")
    )
    assert odpowiedz.startswith(b"HTTP/1.1 200 Connection established\r\n\r\n")
    assert odpowiedz.endswith(b"ECHO:tls-hello")
    # Połączenie idzie na sprawdzony adres IP, nie ponownie na nazwę.
    assert proby == [("93.184.216.34", 443)]


def test_domena_spoza_listy_403_bez_polaczenia():
    odpowiedz, proby = asyncio.run(_rozmowa(_connect("example.com:443", _auth())))
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


def test_niedozwolony_port_403():
    odpowiedz, proby = asyncio.run(_rozmowa(_connect("wykazpodatnikowvat.mf.gov.pl:80", _auth())))
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


@pytest.mark.parametrize(
    "naglowek",
    [
        pytest.param(b"", id="brak-naglowka"),
        pytest.param(_auth(haslo="zle"), id="zle-haslo"),
        pytest.param(_auth(uzytkownik="inny"), id="zly-uzytkownik"),
        pytest.param(b"Proxy-Authorization: Bearer abc\r\n", id="inny-schemat"),
        pytest.param(b"Proxy-Authorization: Basic !!!\r\n", id="zly-base64"),
    ],
)
def test_brak_albo_zle_haslo_407_przed_lista_domen(naglowek):
    """407 także dla domeny SPOZA listy: obcy proces na localhost nie poznaje listy po 403."""
    for cel in ("api-test.ksef.mf.gov.pl:443", "example.com:443"):
        odpowiedz, proby = asyncio.run(_rozmowa(_connect(cel, naglowek)))
        assert odpowiedz.startswith(b"HTTP/1.1 407 "), odpowiedz
        assert b'Proxy-Authenticate: Basic realm="eliczydlo"' in odpowiedz
        assert proby == []


@pytest.mark.parametrize(
    "adresy",
    [
        ["10.0.0.5"],
        ["127.0.0.1"],
        ["169.254.169.254"],
        ["192.168.1.10"],
        ["::1"],
        ["fd00::1"],
        ["::ffff:10.0.0.1"],
        ["93.184.216.34", "172.16.0.1"],  # jeden prywatny w odpowiedzi DNS wystarcza do odmowy
    ],
)
def test_adres_prywatny_po_rozwiazaniu_nazwy_403(adresy):
    odpowiedz, proby = asyncio.run(_rozmowa(_connect("wykazpodatnikowvat.mf.gov.pl:443", _auth()), adresy=adresy))
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


def test_metoda_inna_niz_connect_405():
    odpowiedz, proby = asyncio.run(
        _rozmowa(b"GET http://wykazpodatnikowvat.mf.gov.pl/ HTTP/1.1\r\nHost: wykazpodatnikowvat.mf.gov.pl\r\n" + _auth() + b"\r\n")
    )
    assert odpowiedz.startswith(b"HTTP/1.1 405 ")
    assert proby == []


def test_adres_publiczny():
    assert adres_publiczny("93.184.216.34")
    assert adres_publiczny("2a00:1450:4001:80b::200a")
    for prywatny in ("10.1.2.3", "100.64.0.1", "127.0.0.1", "::1", "fe80::1", "224.0.0.1", "nie-ip"):
        assert not adres_publiczny(prywatny), prywatny


@pytest.mark.parametrize("wpis", ["*.mf.gov.pl", "http://wykazpodatnikowvat.mf.gov.pl", "a b", "host:x", "host:70000"])
def test_zly_wpis_listy_domen_to_blad(wpis):
    with pytest.raises(ValueError):
        wczytaj_liste_domen(wpis)


def test_pusta_lista_domen_to_blad():
    with pytest.raises(ValueError):
        wczytaj_liste_domen("# sam komentarz\n\n")


MAGAZYN = "taxdocumentstorage07.blob.core.windows.net"
DOMENY_Z_WZORCEM = wczytaj_liste_domen("wzorzec:mf-magazyn-jpk\nwzorzec:mf-magazyn-jpk-tst\n")
PRODUKCJA = wczytaj_liste_domen("wzorzec:mf-magazyn-jpk\n")
TESTOWE = wczytaj_liste_domen("wzorzec:mf-magazyn-jpk-tst\n")


@pytest.mark.parametrize("numer", range(0, 100))
def test_wzorzec_produkcji_przepuszcza_numery_00_99(numer):
    """Produkcja MF: wszystkie 100 kont istnieje w DNS, więc każdy numer przechodzi."""
    host = f"taxdocumentstorage{numer:02d}.blob.core.windows.net"
    assert PRODUKCJA.porty_hosta(host) == frozenset({443})


@pytest.mark.parametrize("numer", range(1, 21))
def test_wzorzec_testowy_przepuszcza_numery_01_20(numer):
    """Test MF: konta 01..20, w tym 10..19. Mutacja gubiąca część zakresu czerwieni ten test."""
    host = f"taxdocumentstorage{numer:02d}tst.blob.core.windows.net"
    assert TESTOWE.porty_hosta(host) == frozenset({443})


@pytest.mark.parametrize("numer", [0, *range(21, 100)])
def test_wzorzec_testowy_odrzuca_numery_bez_konta(numer):
    """Nazwy 00tst i 21tst..99tst nie mają konta w DNS (MF używa 01..20): nie wolno ich otworzyć."""
    host = f"taxdocumentstorage{numer:02d}tst.blob.core.windows.net"
    assert TESTOWE.porty_hosta(host) is None


def test_rozdzial_produkcji_i_testu_na_dwa_wzorce():
    """Jeden wzorzec na oba środowiska wpuściłby nazwy testowe na produkcji (i odwrotnie)."""
    assert PRODUKCJA.porty_hosta("taxdocumentstorage07tst.blob.core.windows.net") is None
    assert TESTOWE.porty_hosta("taxdocumentstorage07.blob.core.windows.net") is None


@pytest.mark.parametrize(
    "host",
    [
        "evil.blob.core.windows.net",
        "taxdocumentstorage7.blob.core.windows.net",
        "taxdocumentstorage007.blob.core.windows.net",
        "taxdocumentstorage07.blob.core.windows.net.evil.com",
        "xtaxdocumentstorage07.blob.core.windows.net",
        "taxdocumentstorage07tsttst.blob.core.windows.net",
        "taxdocumentstorage07.blob.core.windows.net\n",
        "taxdocumentstorage07-blob.core.windows.net",
        "blob.core.windows.net",
        "taxdocumentstorage00tst.blob.core.windows.net",
        "taxdocumentstorage21tst.blob.core.windows.net",
        "taxdocumentstorage99tst.blob.core.windows.net",
        # Cyfry spoza ASCII: `[0-9]` w regexie ich nie przyjmuje, `\d` przyjąłby (Unicode).
        "taxdocumentstorage\u0660\u0667.blob.core.windows.net",
        "taxdocumentstorage\uff10\uff17.blob.core.windows.net",
    ],
)
def test_wzorzec_odrzuca_obce_nazwy(host):
    assert DOMENY_Z_WZORCEM.porty_hosta(host) is None


def test_wzorzec_magazynu_przechodzi_tunelem_na_sprawdzony_adres():
    odpowiedz, proby = asyncio.run(
        _rozmowa(_connect(f"{MAGAZYN}:443", _auth()), wyslij_po=b"put-blob", domeny=DOMENY_Z_WZORCEM)
    )
    assert odpowiedz.startswith(b"HTTP/1.1 200 Connection established\r\n\r\n")
    assert odpowiedz.endswith(b"ECHO:put-blob")
    assert proby == [("93.184.216.34", 443)]


def test_wzorzec_z_kropka_koncowa_przechodzi_po_normalizacji():
    odpowiedz, proby = asyncio.run(_rozmowa(_connect(f"{MAGAZYN}.:443", _auth()), domeny=DOMENY_Z_WZORCEM))
    assert odpowiedz.startswith(b"HTTP/1.1 200 ")
    assert proby == [("93.184.216.34", 443)]


@pytest.mark.parametrize(
    ("host", "nazwa"),
    [
        ("taxdocumentstorage07.blob.core.windows.net", "mf-magazyn-jpk"),
        ("taxdocumentstorage07tst.blob.core.windows.net", "mf-magazyn-jpk-tst"),
        ("wykazpodatnikowvat.mf.gov.pl", None),
    ],
)
def test_wzorzec_hosta_nazywa_wzorzec_z_listy(host, nazwa):
    assert DOMENY_Z_WZORCEM.wzorzec_hosta(host) == nazwa


def test_przepuszczony_cel_wzorca_loguje_host_bez_hasla(caplog):
    """Wzorzec magazynu jest szeroki, więc przepuszczony CONNECT zostawia w logu nazwę hosta
    (INFO), a hasło nigdy."""
    with caplog.at_level(logging.INFO, logger="eliczydlo.proxy"):
        odpowiedz, _ = asyncio.run(
            _rozmowa(_connect(f"{MAGAZYN}:443", _auth()), wyslij_po=b"put-blob", domeny=DOMENY_Z_WZORCEM)
        )
    assert odpowiedz.startswith(b"HTTP/1.1 200 ")
    trafienia = [r for r in caplog.records if "wzorzec magazynu" in r.getMessage()]
    assert len(trafienia) == 1
    assert trafienia[0].levelno == logging.INFO
    assert MAGAZYN in trafienia[0].getMessage()
    assert "mf-magazyn-jpk" in trafienia[0].getMessage()
    assert HASLO not in "\n".join(r.getMessage() for r in caplog.records)


def test_host_z_listy_dokladnej_nie_trafia_do_logu_wzorca(caplog):
    with caplog.at_level(logging.INFO, logger="eliczydlo.proxy"):
        odpowiedz, _ = asyncio.run(_rozmowa(_connect("api-test.ksef.mf.gov.pl:443", _auth()), wyslij_po=b"tls-hello"))
    assert odpowiedz.startswith(b"HTTP/1.1 200 ")
    assert not [r for r in caplog.records if "wzorzec magazynu" in r.getMessage()]


def test_wzorzec_tylko_na_porcie_443():
    odpowiedz, proby = asyncio.run(_rozmowa(_connect(f"{MAGAZYN}:80", _auth()), domeny=DOMENY_Z_WZORCEM))
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


def test_wzorzec_z_adresem_prywatnym_403():
    odpowiedz, proby = asyncio.run(
        _rozmowa(_connect(f"{MAGAZYN}:443", _auth()), adresy=["10.0.0.5"], domeny=DOMENY_Z_WZORCEM)
    )
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


@pytest.mark.parametrize(
    "cel",
    [
        "evil.blob.core.windows.net:443",
        "taxdocumentstorage07.blob.core.windows.net.evil.com:443",
        "xtaxdocumentstorage07.blob.core.windows.net:443",
        "taxdocumentstorage07.blob.core.windows.net\n:443",
    ],
)
def test_obca_nazwa_azure_403_bez_polaczenia(cel):
    odpowiedz, proby = asyncio.run(_rozmowa(_connect(cel, _auth()), domeny=DOMENY_Z_WZORCEM))
    assert odpowiedz.startswith(b"HTTP/1.1 403 ")
    assert proby == []


def test_wzorzec_bez_hostow_to_wazna_lista():
    assert wczytaj_liste_domen("wzorzec:mf-magazyn-jpk\nWZORZEC:mf-magazyn-jpk\n") == ListaDomen(
        {}, frozenset({"mf-magazyn-jpk"})
    )


@pytest.mark.parametrize("wpis", ["wzorzec:nieznany", "wzorzec:mf-magazyn-jpk:443", "wzorzec:", "wzorzec:*"])
def test_nieznany_wzorzec_to_blad(wpis):
    with pytest.raises(ValueError, match="nieznany wzorzec"):
        wczytaj_liste_domen(wpis)


def test_lista_domen_z_deploy_to_hosty_z_kodu():
    """`deploy/proxy-domeny.txt` (instalowany jako lista proxy) = hosty, z którymi łączy się
    kod + Drive z A0 + host poczty z wzorca `[mail]`. Domena dopisana albo zgubiona w jednym miejscu czerwieni test."""
    domeny = wczytaj_liste_domen((DEPLOY / "proxy-domeny.txt").read_bytes().decode("utf-8"))
    assert domeny.wzorce == frozenset({"mf-magazyn-jpk", "mf-magazyn-jpk-tst"})
    assert domeny.dokladne == {
        "api.ksef.mf.gov.pl": frozenset({443}),
        "api-test.ksef.mf.gov.pl": frozenset({443}),
        "api-demo.ksef.mf.gov.pl": frozenset({443}),
        "e-dokumenty.mf.gov.pl": frozenset({443}),
        "test-e-dokumenty.mf.gov.pl": frozenset({443}),
        "wykazpodatnikowvat.mf.gov.pl": frozenset({443}),
        "api.github.com": frozenset({443}),
        "api.nbp.pl": frozenset({443}),
        "wyszukiwarkaregontest.stat.gov.pl": frozenset({443}),
        "wyszukiwarkaregon.stat.gov.pl": frozenset({443}),
        "ec.europa.eu": frozenset({443}),
        "oauth2.googleapis.com": frozenset({443}),
        "www.googleapis.com": frozenset({443}),
        "test-bramka.edeklaracje.gov.pl": frozenset({443}),
        "smtp.kowalski.example": frozenset({587}),
    }


def test_main_odmawia_bez_poswiadczenia(tmp_path, monkeypatch, capsys):
    lista = tmp_path / "domeny.txt"
    lista.write_bytes(b"wykazpodatnikowvat.mf.gov.pl\n")
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert proxy_main.main(["--domeny", str(lista)]) == 1
    assert "CREDENTIALS_DIRECTORY" in capsys.readouterr().err

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "proxy_haslo").write_bytes(b"\n")
    assert proxy_main.main(["--domeny", str(lista)]) == 1
    assert "puste" in capsys.readouterr().err


def test_main_odmawia_bez_gniazda_od_systemd(tmp_path, monkeypatch, capsys):
    """Bez aktywacji gniazdem proxy nie otwiera żadnego portu samo."""
    lista = tmp_path / "domeny.txt"
    lista.write_bytes(b"wykazpodatnikowvat.mf.gov.pl\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "proxy_haslo").write_bytes(b"sekret\n")
    monkeypatch.delenv("LISTEN_FDS", raising=False)
    assert proxy_main.main(["--domeny", str(lista)]) == 1
    assert "LISTEN_FDS" in capsys.readouterr().err
    # Cudzy LISTEN_PID (zmienne odziedziczone po rodzicu) to też brak gniazda.
    monkeypatch.setenv("LISTEN_FDS", "1")
    monkeypatch.setenv("LISTEN_PID", str(os.getpid() + 1))
    assert proxy_main.main(["--domeny", str(lista)]) == 1
    assert "LISTEN_FDS" in capsys.readouterr().err


_LINUX = pytest.mark.skipif(sys.platform != "linux", reason="aktywacja gniazdem systemd: tylko Linux (WSL, serwer)")


@pytest.fixture
def katalog_krotki():
    """Krótka ścieżka: adres gniazda unix ma limit 108 bajtów, a TMPDIR bramki na serwerze jest długi."""
    katalog = Path(tempfile.mkdtemp(prefix="kp-", dir="/tmp"))
    yield katalog
    shutil.rmtree(katalog, ignore_errors=True)


def _proxy_jak_z_systemd(nasluch: socket.socket, katalog: Path) -> subprocess.Popen[bytes]:
    """`python -m eliczydlo.proxy` z gniazdem na deskryptorze 3 i LISTEN_PID/LISTEN_FDS, jak od systemd."""
    (katalog / "domeny.txt").write_bytes(b"wykazpodatnikowvat.mf.gov.pl\n")
    (katalog / "proxy_haslo").write_bytes(HASLO.encode() + b"\n")
    srodowisko = {
        **os.environ,
        "CREDENTIALS_DIRECTORY": str(katalog),
        "PYTHONPATH": str(Path(eliczydlo.__file__).resolve().parents[1]),
    }
    # Pośrednik przenosi gniazdo na deskryptor 3 i ustawia LISTEN_PID na własny PID, który po execv
    # dziedziczy proxy (tak robi systemd przed exec).
    posrednik = (
        "import os, sys; os.dup2(int(sys.argv[1]), 3); "
        "os.environ.update(LISTEN_PID=str(os.getpid()), LISTEN_FDS='1'); "
        "os.execv(sys.executable, [sys.executable, '-m', 'eliczydlo.proxy', '--domeny', sys.argv[2]])"
    )
    return subprocess.Popen(
        [sys.executable, "-c", posrednik, str(nasluch.fileno()), str(katalog / "domeny.txt")],
        env=srodowisko,
        pass_fds=(nasluch.fileno(),),
        stderr=subprocess.PIPE,
    )


def _zapytaj_unix(sciezka: Path, zadanie: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as klient:
        klient.settimeout(10)
        klient.connect(str(sciezka))
        klient.sendall(zadanie)
        odpowiedz = b""
        while b"\r\n\r\n" not in odpowiedz:
            kawalek = klient.recv(4096)
            if not kawalek:
                break
            odpowiedz += kawalek
        return odpowiedz


@_LINUX
def test_main_obsluguje_gniazdo_unix_od_systemd(katalog_krotki):
    """Produkcyjna ścieżka startu: gniazdo unix z `eliczydlo-proxy.socket`, hasło, lista domen.
    Cele spoza listy, więc bez sieci: 407 bez hasła, 403 z hasłem."""
    sciezka = katalog_krotki / "proxy.sock"
    nasluch = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    nasluch.bind(str(sciezka))
    nasluch.listen()
    proces = _proxy_jak_z_systemd(nasluch, katalog_krotki)
    nasluch.close()
    try:
        assert _zapytaj_unix(sciezka, _connect("example.com:443")).startswith(b"HTTP/1.1 407 ")
        assert _zapytaj_unix(sciezka, _connect("example.com:443", _auth())).startswith(b"HTTP/1.1 403 ")
    finally:
        proces.terminate()
        _, bledy = proces.communicate(timeout=10)
    assert b"proxy.sock" in bledy, bledy  # log startu podaje gniazdo unix, nie port


@_LINUX
def test_main_odmawia_gniazda_tcp_od_systemd(katalog_krotki):
    nasluch = socket.create_server(("127.0.0.1", 0))
    proces = _proxy_jak_z_systemd(nasluch, katalog_krotki)
    nasluch.close()
    _, bledy = proces.communicate(timeout=30)
    assert proces.returncode == 1
    assert "wyłącznie na gnieździe unix" in bledy.decode("utf-8")


def test_haslo_z_poswiadczenia_bez_konca_linii(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "proxy_haslo").write_bytes(HASLO.encode() + b"\n")
    assert proxy_main.haslo_z_poswiadczenia() == HASLO
