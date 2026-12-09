"""Proxy CONNECT z listą domen i hasłem.

Różnice wobec zwykłego proxy wyjścia na tym samym serwerze:

- **nasłuch na gnieździe unix**, nie na porcie TCP hosta: gniazdo `/run/eliczydlo-proxy/proxy.sock`
  zakłada `eliczydlo-proxy.socket` (aktywacja przez systemd), a prawo do niego ma wyłącznie mostek
  `eliczydlo-proxy-most` z prywatnej przestrzeni sieciowej workera i timerów. Loopback hosta
 (inne proxy bez hasła na 3128, grafana, redis) jest dla nich niewidoczny;
- **hasło** (`Proxy-Authorization: Basic`, użytkownik `eliczydlo`): druga zapora obok praw do
  gniazda. Hasło sprawdzane PRZED listą domen, żeby obcy proces nie poznał listy po kodach
  odpowiedzi;
- lista domen to dokładne nazwy hostów (bez `*.domena`) oraz wzorce z zamkniętego zbioru
  `WZORCE_MAGAZYNOW` (`wzorzec:<nazwa>`): plik listy wybiera wzorzec, ale nie dopisze nowego.
  Kod łączy się z hostami z `deploy/proxy-domeny.txt`, poddomeny nie są potrzebne.

Obrona jak we wzorze: wyłącznie metoda CONNECT; nazwa rozwiązywana RAZ i każdy zwrócony adres
musi być publiczny (prywatne, loopback, link-local, multicast i zarezerwowane odpadają, także
w postaci IPv4-mapped), a połączenie idzie na SPRAWDZONY adres, nie na nazwę (bez drugiego
zapytania DNS, więc bez DNS rebinding); limity połączeń i czasów. Odmowy trafiają do logu
(host, port, powód), nigdy nagłówek z hasłem. Przepuszczenie przez wzorzec magazynu
trafia do logu z nazwą hosta (INFO), bez hasła.

Plik listy: jeden wpis na wiersz, `host[:port[,port...]]` albo `wzorzec:<nazwa>`, `#` zaczyna
komentarz, bez portu 443.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hmac
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

log = logging.getLogger("eliczydlo.proxy")

DOMYSLNY_PORT = 443
MAKS_NAGLOWEK_B = 8192
#: Użytkownik w `Proxy-Authorization` — ten sam, który składa `klienci.sesja`.
UZYTKOWNIK = "eliczydlo"
#: Wzorce nazw wpisywane na liście jako `wzorzec:<nazwa>`. Zbiór zamknięty w kodzie: plik listy
#: wybiera wzorzec, nie może dopisać nowego. Magazyny Azure Blob MF: krok Put Blob wysyłki JPK
#: (`jpk/bramka.py`) wgrywa część na adres z odpowiedzi bramki, więc hosta nie da się wpisać z góry.
#: Dwa wzorce, bo produkcja i test mają różne zbiory nazw (specyfikacja JPK 5.6.0). Produkcja:
#: `taxdocumentstorage00`..`99`, wszystkie istnieją w DNS. Test: tylko 01..20. Nazwy 00tst i 21tst..99tst
#: nie istnieją, więc mogłaby je zarejestrować obca osoba i otworzyć kanał wypływu z workera. `[0-9]`
#: pasuje wyłącznie do cyfr ASCII. Zakotwiczenie obu końców: bez niego `xtaxdocumentstorage07...`
#: albo `...net.evil.com` przeszłyby jako podciąg.
WZORCE_MAGAZYNOW: dict[str, re.Pattern[str]] = {
    "mf-magazyn-jpk": re.compile(r"^taxdocumentstorage[0-9]{2}\.blob\.core\.windows\.net\Z"),
    "mf-magazyn-jpk-tst": re.compile(
        r"^taxdocumentstorage(?:0[1-9]|1[0-9]|20)tst\.blob\.core\.windows\.net\Z"
    ),
}
PREFIKS_WZORCA = "wzorzec:"

Resolver = Callable[[str, int], Awaitable[list[str]]]
Laczenie = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]

_STATUSY = {
    400: "Bad Request",
    403: "Forbidden",
    405: "Method Not Allowed",
    407: "Proxy Authentication Required",
    431: "Request Header Fields Too Large",
    502: "Bad Gateway",
    503: "Service Unavailable",
}


class Odmowa(Exception):
    """Odmowa połączenia z kodem HTTP odpowiedzi proxy."""

    def __init__(self, kod: int, powod: str) -> None:
        super().__init__(powod)
        self.kod = kod
        self.powod = powod


@dataclass(frozen=True)
class ListaDomen:
    """Lista proxy: dokładne hosty z dozwolonymi portami i nazwy wzorców z `WZORCE_MAGAZYNOW`."""

    dokladne: dict[str, frozenset[int]]
    wzorce: frozenset[str]

    def porty_hosta(self, host: str) -> frozenset[int] | None:
        """Dozwolone porty hosta albo None, gdy hosta nie ma na liście. Host już znormalizowany:
        małe litery, bez kropki końcowej."""
        porty = self.dokladne.get(host)
        if porty is not None:
            return porty
        if self.wzorzec_hosta(host) is not None:
            return frozenset({DOMYSLNY_PORT})
        return None

    def wzorzec_hosta(self, host: str) -> str | None:
        """Nazwa wzorca z listy, któremu pasuje `host`, albo None. Wywołujący pyta o to
        tylko dla hosta spoza listy dokładnych nazw, bo to on decyduje o logu przepuszczenia."""
        for nazwa in sorted(self.wzorce):
            if WZORCE_MAGAZYNOW[nazwa].search(host):
                return nazwa
        return None


def wczytaj_liste_domen(tekst: str) -> ListaDomen:
    """Lista z treści pliku. Zły wpis to wyjątek: proxy z listą przyciętą po cichu odmawiałoby
    domen, które właściciel uważa za dozwolone."""
    dokladne: dict[str, frozenset[int]] = {}
    wzorce: set[str] = set()
    for surowy in tekst.splitlines():
        wiersz = surowy.split("#", 1)[0].strip().lower()
        if not wiersz:
            continue
        if wiersz.startswith(PREFIKS_WZORCA):
            nazwa = wiersz.removeprefix(PREFIKS_WZORCA)
            if nazwa not in WZORCE_MAGAZYNOW:
                raise ValueError(f"nieznany wzorzec na liście domen: {surowy!r}")
            wzorce.add(nazwa)
            continue
        host, _, porty = wiersz.partition(":")
        host = host.strip().rstrip(".")
        if not host or any(znak in host for znak in "/* \t"):
            raise ValueError(f"zły wpis listy domen: {surowy!r}")
        try:
            zbior = frozenset(int(p) for p in porty.split(",") if p.strip()) or frozenset({DOMYSLNY_PORT})
        except ValueError:
            raise ValueError(f"zły port na liście domen: {surowy!r}") from None
        if any(not 0 < p < 65536 for p in zbior):
            raise ValueError(f"port poza zakresem: {surowy!r}")
        dokladne[host] = dokladne.get(host, frozenset()) | zbior
    if not dokladne and not wzorce:
        raise ValueError("lista domen jest pusta")
    return ListaDomen(dokladne, frozenset(wzorce))


def adres_publiczny(adres: str) -> bool:
    """True tylko dla adresu globalnie routowalnego (IPv4-mapped i 6to4 sprawdzane jako IPv4)."""
    try:
        ip = ipaddress.ip_address(adres.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
    return ip.is_global and not ip.is_multicast


def poswiadczenie_poprawne(naglowki: dict[str, str], haslo: str) -> bool:
    """Czy `Proxy-Authorization` niesie `Basic` z użytkownikiem `eliczydlo` i tym hasłem.
    Porównanie w stałym czasie."""
    schemat, _, dane = naglowki.get("proxy-authorization", "").partition(" ")
    if schemat.lower() != "basic":
        return False
    try:
        surowe = base64.b64decode(dane.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(surowe, f"{UZYTKOWNIK}:{haslo}".encode())


async def rozwiaz_systemowo(host: str, port: int) -> list[str]:
    petla = asyncio.get_running_loop()
    info = await petla.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    widziane: list[str] = []
    for *_, sockaddr in info:
        adres = str(sockaddr[0])
        if adres not in widziane:
            widziane.append(adres)
    return widziane


async def _polacz_tcp(host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(host, port)


@dataclass(frozen=True)
class LimityProxy:
    maks_polaczen: int = 20
    czas_naglowka_s: float = 10.0
    czas_nawiazania_s: float = 10.0
    czas_bezczynnosci_s: float = 120.0
    czas_calkowity_s: float = 3600.0


def _naglowki(surowy: bytes) -> tuple[str, dict[str, str]]:
    """Wiersz żądania i nagłówki (nazwy małymi literami)."""
    linie = surowy.decode("latin-1").split("\r\n")
    naglowki: dict[str, str] = {}
    for linia in linie[1:]:
        nazwa, separator, wartosc = linia.partition(":")
        if separator:
            naglowki[nazwa.strip().lower()] = wartosc.strip()
    return linie[0], naglowki


class Proxy:
    def __init__(
        self,
        domeny: ListaDomen,
        haslo: str,
        *,
        resolver: Resolver = rozwiaz_systemowo,
        polacz: Laczenie = _polacz_tcp,
        limity: LimityProxy | None = None,
    ) -> None:
        if not haslo:
            raise ValueError("puste hasło proxy")
        self.domeny = domeny
        self._haslo = haslo
        self.resolver = resolver
        self.polacz = polacz
        self.limity = limity or LimityProxy()
        self.aktywne = 0
        self.odmowy = 0

    async def sprawdz_cel(self, host: str, port: int) -> list[str]:
        """Lista SPRAWDZONYCH adresów IP celu albo `Odmowa`."""
        porty = self.domeny.porty_hosta(host)
        if porty is None:
            raise Odmowa(403, "host spoza listy domen")
        if port not in porty:
            raise Odmowa(403, "port niedozwolony dla hosta")
        try:
            adresy = [str(ipaddress.ip_address(host))]  # literał IP z listy nadal musi być publiczny
        except ValueError:
            try:
                adresy = await asyncio.wait_for(self.resolver(host, port), self.limity.czas_nawiazania_s)
            except (OSError, TimeoutError):
                raise Odmowa(502, "nie udało się rozwiązać nazwy") from None
        if not adresy:
            raise Odmowa(502, "brak adresów")
        if not all(adres_publiczny(a) for a in adresy):
            raise Odmowa(403, "adres nie jest publiczny")
        return adresy

    @staticmethod
    async def _odpowiedz(w: asyncio.StreamWriter, kod: int, dodatkowe: str = "") -> None:
        with contextlib.suppress(OSError):
            w.write(
                f"HTTP/1.1 {kod} {_STATUSY[kod]}\r\n{dodatkowe}Connection: close\r\n"
                "Content-Length: 0\r\n\r\n".encode("ascii")
            )
            await w.drain()

    @staticmethod
    async def _zamknij(w: asyncio.StreamWriter) -> None:
        with contextlib.suppress(Exception):
            w.close()
            await w.wait_closed()

    async def obsluz(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        if self.aktywne >= self.limity.maks_polaczen:
            log.warning("odmowa: limit połączeń (%s)", self.limity.maks_polaczen)
            self.odmowy += 1
            await self._odpowiedz(w, 503)
            await self._zamknij(w)
            return
        self.aktywne += 1
        try:
            await asyncio.wait_for(self._sesja(r, w), self.limity.czas_calkowity_s)
        except TimeoutError:
            log.info("tunel przekroczył limit czasu")
        except Exception:
            log.exception("błąd proxy")
        finally:
            self.aktywne -= 1
            await self._zamknij(w)

    async def _odmow(self, w: asyncio.StreamWriter, kod: int, opis: str, dodatkowe: str = "") -> None:
        self.odmowy += 1
        log.warning("odmowa (%s): %s", kod, opis)
        await self._odpowiedz(w, kod, dodatkowe)

    async def _sesja(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            surowy = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), self.limity.czas_naglowka_s)
        except asyncio.LimitOverrunError:
            await self._odmow(w, 431, "za długi nagłówek")
            return
        except (asyncio.IncompleteReadError, TimeoutError):
            await self._odmow(w, 400, "niepełny nagłówek")
            return
        wiersz, naglowki = _naglowki(surowy)
        czesci = wiersz.split(" ")
        if len(czesci) != 3 or czesci[0] != "CONNECT" or not czesci[2].startswith("HTTP/1."):
            await self._odmow(w, 405, "metoda inna niż CONNECT")
            return
        if not poswiadczenie_poprawne(naglowki, self._haslo):
            await self._odmow(
                w, 407, "brak albo złe hasło", 'Proxy-Authenticate: Basic realm="eliczydlo"\r\n'
            )
            return
        host, _, port_txt = czesci[1].rpartition(":")
        host = host.strip("[]").lower().rstrip(".")
        if not host or not port_txt.isdigit() or not 0 < int(port_txt) < 65536:
            await self._odmow(w, 400, "zły cel CONNECT")
            return
        port = int(port_txt)
        try:
            adresy = await self.sprawdz_cel(host, port)
        except Odmowa as o:
            await self._odmow(w, o.kod, f"CONNECT {host[:100]}:{port}: {o.powod}")
            return
        if host not in self.domeny.dokladne:
            # Wzorzec magazynu jest szeroki (numery hostów): nazwa hosta w logu pokazuje,
            # które magazyny wysyłka faktycznie używa.
            log.info(
                "CONNECT przez wzorzec magazynu %s: %s:%s",
                self.domeny.wzorzec_hosta(host),
                host,
                port,
            )
        cel_r: asyncio.StreamReader | None = None
        cel_w: asyncio.StreamWriter | None = None
        for ip in adresy:  # na SPRAWDZONY adres, nigdy ponownie na nazwę
            try:
                cel_r, cel_w = await asyncio.wait_for(self.polacz(ip, port), self.limity.czas_nawiazania_s)
                break
            except (OSError, TimeoutError):
                continue
        if cel_r is None or cel_w is None:
            await self._odmow(w, 502, f"CONNECT {host[:100]}:{port}: brak połączenia")
            return
        try:
            w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await w.drain()
            await asyncio.gather(self._przepisz(r, cel_w), self._przepisz(cel_r, w))
        finally:
            await self._zamknij(cel_w)

    async def _przepisz(self, zrodlo: asyncio.StreamReader, cel: asyncio.StreamWriter) -> None:
        try:
            while True:
                dane = await asyncio.wait_for(zrodlo.read(65536), self.limity.czas_bezczynnosci_s)
                if not dane:
                    break
                cel.write(dane)
                await cel.drain()
        except (TimeoutError, OSError):
            pass
        finally:
            with contextlib.suppress(Exception):
                if cel.can_write_eof():
                    cel.write_eof()
                else:
                    cel.close()

    async def uruchom(self, gniazdo: socket.socket) -> asyncio.Server:
        """Serwer na gotowym gnieździe nasłuchującym: unix od systemd w produkcji, TCP w testach."""
        return await asyncio.start_server(self.obsluz, sock=gniazdo, limit=MAKS_NAGLOWEK_B)
