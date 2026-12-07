"""`python -m eliczydlo.proxy` — unit `eliczydlo-proxy.service`.

Wszystkie parametry są wymagane (reguła 5): gniazdo nasłuchu przekazuje systemd
(`eliczydlo-proxy.socket`, `LISTEN_FDS=1`, gniazdo unix), listę domen plik z
`deploy/proxy-domeny.txt`, hasło poświadczenie systemd `proxy_haslo`
(`LoadCredentialEncrypted=`). Brak któregokolwiek to odmowa startu, nie proxy bez hasła.
Proxy samo nie otwiera żadnego portu: gniazdo inne niż unix to także odmowa (poprawka
1b — port TCP na loopbacku hosta byłby osiągalny dla każdej usługi na serwerze).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import socket
import sys
from pathlib import Path

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.proxy.serwer import Proxy, wczytaj_liste_domen

#: Nazwa poświadczenia z hasłem — ta sama, z której worker składa `HTTPS_PROXY`.
POSWIADCZENIE = "proxy_haslo"
#: Pierwszy deskryptor przekazywany przez systemd (`SD_LISTEN_FDS_START`, sd_listen_fds(3)).
PIERWSZY_DESKRYPTOR = 3


def haslo_z_poswiadczenia() -> str:
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        raise KonfiguracjaError(
            f"brak zmiennej CREDENTIALS_DIRECTORY: uruchom przez unit z LoadCredentialEncrypted={POSWIADCZENIE}:...", kod="konfiguracja.start_proxy"
        )
    plik = Path(katalog) / POSWIADCZENIE
    if not plik.is_file():
        raise KonfiguracjaError(f"brak poświadczenia {plik}", kod="konfiguracja.start_proxy")
    haslo = plik.read_bytes().decode("utf-8").rstrip("\r\n")
    if not haslo:
        raise KonfiguracjaError(f"poświadczenie {plik} jest puste", kod="konfiguracja.start_proxy")
    return haslo


def gniazdo_z_systemd() -> socket.socket:
    """Jedno nasłuchujące gniazdo unix z aktywacji przez systemd (protokół sd_listen_fds)."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise KonfiguracjaError(
            "brak gniazda od systemd (LISTEN_PID/LISTEN_FDS=1): uruchom przez eliczydlo-proxy.socket", kod="konfiguracja.start_proxy"
        )
    for zmienna in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        os.environ.pop(zmienna, None)
    gniazdo = socket.socket(fileno=PIERWSZY_DESKRYPTOR)
    if gniazdo.family != getattr(socket, "AF_UNIX", None) or gniazdo.type != socket.SOCK_STREAM:
        gniazdo.close()
        raise KonfiguracjaError("proxy nasłuchuje wyłącznie na gnieździe unix (ListenStream=/run/...), nie na porcie", kod="konfiguracja.start_proxy")
    return gniazdo


async def _pracuj(proxy: Proxy, gniazdo: socket.socket) -> None:
    serwer = await proxy.uruchom(gniazdo)
    logging.getLogger("eliczydlo.proxy").info(
        "proxy nasłuchuje na %s, hosty: %s, wzorce: %s",
        gniazdo.getsockname(),
        ", ".join(sorted(proxy.domeny.dokladne)),
        ", ".join(sorted(proxy.domeny.wzorce)),
    )
    stop = asyncio.Event()
    petla = asyncio.get_running_loop()
    for sygnal in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            petla.add_signal_handler(sygnal, stop.set)
    async with serwer:
        await stop.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eliczydlo-proxy", description="Proxy CONNECT workera księgowości")
    parser.add_argument("--domeny", required=True, metavar="PLIK", help="lista dozwolonych hostów")
    args = parser.parse_args(argv)
    try:
        domeny = wczytaj_liste_domen(Path(args.domeny).read_bytes().decode("utf-8"))
        proxy = Proxy(domeny, haslo_z_poswiadczenia())
        gniazdo = gniazdo_z_systemd()
    except (KonfiguracjaError, ValueError, OSError) as blad:
        print(f"BŁĄD: {blad}", file=sys.stderr)
        return 1
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(_pracuj(proxy, gniazdo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
