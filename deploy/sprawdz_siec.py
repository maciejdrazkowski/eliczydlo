"""Kontrakt sieci procesów eliczydlo.

Uruchamia go deploy/sprawdz_siec.sh przez `systemd-run` z właściwościami sieci workera, czyli Z WNĘTRZA
przestrzeni /run/netns/eliczydlo. Tylko biblioteka standardowa (opcja --httpx dokłada próbę przez kod programu).

Oczekiwane:
- porty loopbacku hosta (proxy 3128 bez hasła, grafana 3000, redis 6379, ssh 22) i internet z pominięciem
  proxy są NIEOSIĄGALNE;
- 127.0.0.1:3129 to proxy księgowości: bez hasła 407, z hasłem dozwolona domena 200, spoza listy 403.
Kod wyjścia 0 tylko wtedy, gdy każdy punkt zgadza się z oczekiwaniem.
"""

from __future__ import annotations

import argparse
import base64
import os
import socket
import sys
from pathlib import Path

NIEOSIAGALNE = (
    ("127.0.0.1", 3128, "inne proxy (bez hasła, ma wiele domen)"),
    ("127.0.0.1", 3000, "grafana"),
    ("127.0.0.1", 6379, "redis"),
    ("127.0.0.1", 22, "ssh hosta"),
    ("1.1.1.1", 443, "internet z pominięciem proxy"),
)
PROXY = ("127.0.0.1", 3129)
DOZWOLONY = "api-test.ksef.mf.gov.pl:443"
NIEDOZWOLONY = "example.com:443"
CZAS_S = 5.0


def nieosiagalny(host: str, port: int) -> tuple[bool, str]:
    try:
        polaczenie = socket.create_connection((host, port), CZAS_S)
    except OSError as blad:
        return True, f"{type(blad).__name__}: {blad}"
    polaczenie.close()
    return False, "połączenie nawiązane"


def odpowiedz_proxy(cel: str, haslo: str | None) -> str:
    """Pierwsza linia odpowiedzi proxy na CONNECT (np. `HTTP/1.1 407 ...`) albo opis błędu połączenia."""
    naglowki = f"CONNECT {cel} HTTP/1.1\r\nHost: {cel}\r\n"
    if haslo is not None:
        token = base64.b64encode(f"eliczydlo:{haslo}".encode()).decode()
        naglowki += f"Proxy-Authorization: Basic {token}\r\n"
    try:
        with socket.create_connection(PROXY, CZAS_S) as polaczenie:
            polaczenie.settimeout(30)
            polaczenie.sendall((naglowki + "\r\n").encode())
            dane = b""
            while b"\r\n" not in dane:
                kawalek = polaczenie.recv(1024)
                if not kawalek:
                    break
                dane += kawalek
    except OSError as blad:
        return f"{type(blad).__name__}: {blad}"
    return dane.split(b"\r\n", 1)[0].decode("latin-1")


def haslo_proxy() -> str:
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        sys.exit("BŁĄD: brak CREDENTIALS_DIRECTORY (LoadCredentialEncrypted=proxy_haslo:...)")
    return (Path(katalog) / "proxy_haslo").read_bytes().decode("utf-8").rstrip("\r\n")


def proba_httpx() -> str:
    """HTTPS przez kod programu: `klienci.sesja` składa HTTPS_PROXY z poświadczenia, httpx idzie przez 3129."""
    import httpx  # noqa: PLC0415 - tylko z venv programu

    from eliczydlo.klienci import sesja  # noqa: PLC0415

    sesja.ustaw_proxy_z_poswiadczen()
    return str(httpx.get("https://wykazpodatnikowvat.mf.gov.pl/", timeout=30).status_code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--httpx", action="store_true", help="dodatkowo HTTPS przez klienci.sesja i httpx")
    args = parser.parse_args(argv)
    wyniki: list[tuple[bool, str]] = []
    for host, port, opis in NIEOSIAGALNE:
        ok, szczegol = nieosiagalny(host, port)
        wyniki.append((ok, f"{host}:{port} ({opis}) nieosiągalny — {szczegol}"))
    haslo = haslo_proxy()
    for cel, z_haslem, oczekiwany in (
        (DOZWOLONY, False, "407"),
        (NIEDOZWOLONY, False, "407"),
        (DOZWOLONY, True, "200"),
        (NIEDOZWOLONY, True, "403"),
    ):
        linia = odpowiedz_proxy(cel, haslo if z_haslem else None)
        kod = linia.split(" ")[1] if linia.startswith("HTTP/1.1 ") else ""
        opis = "z hasłem" if z_haslem else "bez hasła"
        wyniki.append((kod == oczekiwany, f"{PROXY[0]}:{PROXY[1]} CONNECT {cel} {opis}: oczekiwane {oczekiwany}, jest {linia!r}"))
    if args.httpx:
        try:
            status = proba_httpx()
            wyniki.append((True, f"httpx przez klienci.sesja -> https://wykazpodatnikowvat.mf.gov.pl/ HTTP {status}"))
        except Exception as blad:  # noqa: BLE001 - każdy błąd to wynik kontraktu, nie wyjątek skryptu
            wyniki.append((False, f"httpx przez klienci.sesja: {type(blad).__name__}: {blad}"))
    for ok, opis in wyniki:
        print(("OK    " if ok else "BŁĄD  ") + opis)
    zle = sum(1 for ok, _ in wyniki if not ok)
    print(f"sprawdz_siec.py: {'OK' if not zle else f'BŁĄD ({zle} z {len(wyniki)})'}")
    return 0 if not zle else 1


if __name__ == "__main__":
    sys.exit(main())
