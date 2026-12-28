"""Łącze laptopa z serwerem: `ssh` uruchamiający `eliczydlo zdalnie`.

Strona laptopa protokołu z `klienci/wykonawca_zdalny.py`. Jedno wywołanie to
jeden proces `ssh` (ścieżka, alias serwera i polecenie z sekcji `[zdalny]`
configu), któremu klient wysyła jedno żądanie JSON na stdin i z którego czyta
linię nagłówka i, tylko dla `kopia` i `plik`, surowe bajty o rozmiarze i
SHA-256 z nagłówka. Niczego nie przekazuje powłoce: `ssh` dostaje listę
argumentów, a `BatchMode=yes` wyklucza pytania o hasło w tle (klucz z hasłem
trzyma usługa kluczy ssh (`ssh-add`) albo wskazuje go `plik_klucza`).

Rodzaje porażki (każdy to osobny wyjątek, bo okno robi po nich co innego):

- `OknoError`: nic nie zostało zmienione na serwerze. Albo
  polecenie do serwera w ogóle nie poszło (brak `ssh`, brak sieci, odmowa
  klucza, limit czasu przed wysłaniem), albo poszło operacji bez skutku
  (odczyt, `kopia`, `plik`, `stan`), którą można powtórzyć.
- `WynikNierozstrzygniety`: zapis został wysłany do serwera, a odpowiedzi
  nie ma (zerwane połączenie, limit czasu, uszkodzona odpowiedź). Serwer mógł
  go wykonać. Nie wolno wysłać go drugi raz pod nowym `command_id`; dowód daje
  `stan` z tym samym `command_id` (wpisy dziennika serwera).
- `OdmowaSerweraError`: serwer odpowiedział odmową protokołu (`kod` to
  `wykonawca_zdalny.KOD_*`: kopia nieaktualna, brak potwierdzenia, rozjazd
  wersji itd.). Odmowa wykonawcy przed adapterem nic nie wykonuje.
- Wyjątek adaptera (kod `wyjatek`) wraca jako ta sama klasa, co na serwerze
  (rejestr kodeka), albo jako `OdmowaZdalnaError`.

Czy polecenie dotarło do serwera, klient poznaje z komunikatów `ssh -v` na
stderr: wiersz `Authenticated to ...` pojawia się po uwierzytelnieniu (OpenSSH
wypisuje go zwykłym komunikatem, bez przedrostka `debug`), a wiersz `Sending
command:` tuż przed zleceniem polecenia. Od pierwszego z nich polecenie może już
wyjść do serwera, więc odebrany jakikolwiek bajt odpowiedzi też to dowodzi.
Przy braku takiego dowodu polecenie na pewno nie ruszyło. Samo
zapisanie żądania do rury `ssh` niczego nie dowodzi (`ssh` buforuje je, zanim
nawiąże połączenie).

Potwierdzenie (`potwierdzenie=True`) klient przekazuje wyłącznie wtedy, gdy
wywołujący poda je jawnie; sam go nie ustawia.

Do logu idzie tylko operacja, nazwa adaptera, `command_id`, czas wywołania i
rodzaj wyniku: nigdy argumenty ani wyniki (kwoty i dane z księgi)."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final, NoReturn

from eliczydlo.bledy import (
    nazwa_bledu,
    KodekZdalnyError,
    KonfiguracjaError,
    OknoError,
    WynikNierozstrzygniety,
)
from eliczydlo import __version__
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja, zdalne
from eliczydlo.klienci import zdalne_kodek as kodek

__all__ = [
    "LIMITY_STANDARDOWE",
    "KlientZdalny",
    "LimityCzasu",
    "OdmowaSerweraError",
]

log = logging.getLogger(__name__)

#: Największa linia nagłówka odpowiedzi (wynik adaptera jest w nagłówku).
LIMIT_NAGLOWKA: Final = 64 * 1024 * 1024
#: Największy plik odbierany operacjami `kopia` i `plik`.
LIMIT_PLIKU: Final = 512 * 1024 * 1024
_KAWALEK: Final = 1024 * 1024
#: Ile ostatnich wierszy błędów `ssh` (bez wierszy diagnostycznych) pamiętać.
_WIERSZY_BLEDU: Final = 20
_DLUGOSC_WIERSZA: Final = 200
_SENDING_COMMAND: Final = "Sending command:"
#: Wiersz `ssh -v` po udanym uwierzytelnieniu (`verbose` w OpenSSH, więc bez przedrostka
#: `debug`): od tej chwili polecenie może już wyjść do serwera.
_UWIERZYTELNIONO: Final = "Authenticated to "
_HOST: Final = re.compile(r"[A-Za-z0-9_][^\s\x00-\x1f]*")


class OdmowaSerweraError(RuntimeError):
    """Odmowa protokołu od wykonawcy na serwerze. `kod` to maszynowy powód
    (`wykonawca_zdalny.KOD_*`), treść to zdanie dla człowieka."""

    def __init__(self, kod: str, tresc: str) -> None:
        super().__init__(tresc)
        self.kod = kod


@dataclass(frozen=True)
class LimityCzasu:
    """Limity czasu w sekundach: nawiązanie połączenia (`ssh ConnectTimeout`),
    całe wywołanie odczytu, całe wywołanie zapisu (adaptery sieciowe, np.
    KSeF, trwają długo) i pobranie kopii albo pliku."""

    polaczenie_s: int
    odpowiedz_s: int
    zapis_s: int
    kopia_s: int

    def __post_init__(self) -> None:
        for nazwa in ("polaczenie_s", "odpowiedz_s", "zapis_s", "kopia_s"):
            wartosc = getattr(self, nazwa)
            if isinstance(wartosc, bool) or not isinstance(wartosc, int) or wartosc <= 0:
                raise ValueError(f"Limit czasu {nazwa} musi być dodatnią liczbą całkowitą sekund, jest {wartosc!r}.")


#: Limity okna (stałe techniczne łącza; zapis ma zapas ponad limit jednostki
#: na serwerze).
LIMITY_STANDARDOWE: Final = LimityCzasu(polaczenie_s=15, odpowiedz_s=60, zapis_s=900, kopia_s=600)


class _Zerwanie(Exception):  # noqa: N818 - wewnętrzny sygnał, nie błąd dla wywołującego
    """Odpowiedź nie doszła w całości albo jest uszkodzona."""


class _Stderr:
    """Czyta stderr `ssh`: zapamiętuje, czy polecenie poszło do serwera, i
    ostatnie wiersze błędów (bez wierszy `debug`)."""

    def __init__(self) -> None:
        self.wyslano = threading.Event()
        self.wiersze: deque[str] = deque(maxlen=_WIERSZY_BLEDU)

    def czytaj(self, strumien: IO[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            for surowa in strumien:
                wiersz = surowa.decode("utf-8", "replace").rstrip()
                if wiersz.startswith(_UWIERZYTELNIONO):
                    # To nie jest tekst błędu, tylko dowód, że uwierzytelnienie się udało.
                    self.wyslano.set()
                elif wiersz.startswith("debug"):
                    if _SENDING_COMMAND in wiersz:
                        self.wyslano.set()
                elif wiersz:
                    self.wiersze.append(wiersz[:_DLUGOSC_WIERSZA])

    def opis(self) -> str:
        return "; ".join(self.wiersze)


def _flagi_procesu(platforma: str) -> int:
    """Na Windows `ssh.exe` nie otwiera okna konsoli obok okna programu."""
    if platforma == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _pisz_zadanie(strumien: IO[bytes], dane: bytes) -> None:
    with contextlib.suppress(OSError, ValueError):
        strumien.write(dane)
        strumien.flush()
    with contextlib.suppress(OSError, ValueError):
        strumien.close()


def _migracje_programu() -> list[str]:
    return sorted(p.stem for p in db.dostepne_migracje())


class KlientZdalny:
    """Łącze z serwerem według sekcji `[zdalny]` configu laptopa.

    Brak sekcji albo klucza `[zdalny]` to odmowa z nazwą klucza już przy
    tworzeniu klienta (`sesja.ustawienia_zdalne`). `plik_klucza` (opcjonalny)
    wskazuje klucz prywatny; bez niego `ssh` korzysta z kluczy dodanych `ssh-add` i z
    `~/.ssh/config` aliasu `host`. `srodowisko` podmienia zmienne procesu
    `ssh` (domyślnie dziedziczone)."""

    def __init__(
        self,
        cfg: Konfiguracja,
        *,
        limity: LimityCzasu = LIMITY_STANDARDOWE,
        plik_klucza: Path | None = None,
        srodowisko: Mapping[str, str] | None = None,
    ) -> None:
        self._cfg = cfg
        self._ustawienia = sesja.ustawienia_zdalne(cfg)
        if _HOST.fullmatch(self._ustawienia.host) is None:
            raise KonfiguracjaError(
                f"config.toml [zdalny] host = {self._ustawienia.host!r}: nazwa hosta nie może zaczynać się od "
                "myślnika ani zawierać spacji i znaków sterujących.", kod="konfiguracja.sesji"
            )
        self._limity = limity
        self._plik_klucza = plik_klucza
        self._srodowisko = dict(srodowisko) if srodowisko is not None else None

    # --- polecenie ssh ------------------------------------------------------

    def argumenty_ssh(self) -> list[str]:
        """Lista argumentów procesu `ssh` (bez powłoki)."""
        argumenty = [
            self._ustawienia.ssh,
            "-v",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={self._limity.polaczenie_s}",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            # Kopia bazy idzie łączem po każdym zapisie, więc kompresja zmniejsza ten ruch; SHA-256 liczy się po rozpakowaniu.
            "-o",
            "Compression=yes",
            "-o",
            "ClearAllForwardings=yes",
            # Połączenie ma być bezpośrednie: przy masterze z ~/.ssh/config klient
            # przez multipleksowanie nie uwierzytelnia się sam i nie loguje, co wysłał.
            "-o",
            "ControlMaster=no",
            "-o",
            "ControlPath=none",
        ]
        if self._plik_klucza is not None:
            argumenty += ["-i", str(self._plik_klucza), "-o", "IdentitiesOnly=yes"]
        argumenty += [self._ustawienia.host, self._ustawienia.polecenie]
        return argumenty

    # --- jedno wywołanie ----------------------------------------------------

    def _rozmowa(
        self,
        zadanie: dict[str, Any],
        *,
        nazwa: str,
        limit_s: int,
        zapis: bool,
        cel: Path | None = None,
    ) -> dict[str, Any]:
        """Wywołanie z pomiarem czasu: do logu idzie operacja, nazwa, czas i
        rodzaj wyniku, nigdy argumenty ani wyniki."""
        start = time.monotonic()
        wynik = "ok"
        try:
            return self._ssh(zadanie, nazwa=nazwa, limit_s=limit_s, zapis=zapis, cel=cel)
        except OdmowaSerweraError as blad:
            wynik = f"odmowa {blad.kod}"
            raise
        except WynikNierozstrzygniety:
            wynik = "nierozstrzygniety"
            raise
        except OknoError:
            wynik = "polaczenie"
            raise
        except Exception as blad:
            wynik = f"wyjatek {nazwa_bledu(blad)}"
            raise
        finally:
            log.info(
                "zdalny: %s %s, command_id %s, %.3f s, %s",
                zadanie["op"],
                nazwa,
                zadanie.get("command_id", "-"),
                time.monotonic() - start,
                wynik,
            )

    def _ssh(
        self, zadanie: dict[str, Any], *, nazwa: str, limit_s: int, zapis: bool, cel: Path | None
    ) -> dict[str, Any]:
        op = zadanie["op"]
        surowe = kodek.do_json(zadanie).encode("utf-8")
        try:
            proces = subprocess.Popen(
                self.argumenty_ssh(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._srodowisko,
                creationflags=_flagi_procesu(sys.platform),
            )
        except OSError as blad:
            raise OknoError(
                f"Nie uruchomiono ssh ({self._ustawienia.ssh}): {blad.strerror or type(blad).__name__}. "
                "Nic nie zostało wykonane.", kod="okno.brak_polaczenia"
            ) from blad
        assert proces.stdin is not None and proces.stdout is not None and proces.stderr is not None
        stderr = _Stderr()
        watki = [
            threading.Thread(target=_pisz_zadanie, args=(proces.stdin, surowe), daemon=True),
            threading.Thread(target=stderr.czytaj, args=(proces.stderr,), daemon=True),
        ]
        przekroczono = threading.Event()

        def _zabij() -> None:
            przekroczono.set()
            with contextlib.suppress(OSError):
                proces.kill()

        zegar = threading.Timer(limit_s, _zabij)
        zegar.daemon = True
        odebrano = [0]
        try:
            for watek in watki:
                watek.start()
            zegar.start()
            try:
                naglowek = self._odbierz(proces.stdout, op, zadanie, cel, odebrano)
            except _Zerwanie as blad:
                powod = f"przekroczono limit czasu {limit_s} s" if przekroczono.is_set() else str(blad)
                self._zerwanie(
                    powod,
                    stderr,
                    watki[1],
                    proces,
                    odebrano=odebrano[0],
                    zapis=zapis,
                    zadanie=zadanie,
                    nazwa=nazwa,
                )
            if not naglowek["ok"]:
                self._odmowa(naglowek)
            return naglowek
        finally:
            zegar.cancel()
            with contextlib.suppress(OSError):
                proces.stdout.close()
            try:
                proces.wait(timeout=5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    proces.kill()
                proces.wait()
            for watek in watki:
                if watek.ident is not None:
                    watek.join(timeout=5)
            for strumien in (proces.stdin, proces.stderr):
                with contextlib.suppress(OSError, ValueError):
                    strumien.close()

    def _zerwanie(
        self,
        powod: str,
        stderr: _Stderr,
        watek_stderr: threading.Thread,
        proces: subprocess.Popen[bytes],
        *,
        odebrano: int,
        zapis: bool,
        zadanie: dict[str, Any],
        nazwa: str,
    ) -> NoReturn:
        """Zamienia brak pełnej odpowiedzi na właściwy wyjątek. Najpierw
        czeka na koniec `ssh` (zamknięty stdout oznacza, że kończy) i na
        dokończenie czytania stderr, bo od niego zależy, czy polecenie
        dotarło do serwera."""
        try:
            kod: int | None = proces.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kod = None
            with contextlib.suppress(OSError):
                proces.kill()
            proces.wait()
        watek_stderr.join(timeout=5)
        wyslano = stderr.wyslano.is_set() or odebrano > 0
        szczegol = stderr.opis()
        opis = powod + (f" (ssh: {szczegol})" if szczegol else "") + (f", kod {kod}" if kod not in (None, 0) else "")
        if wyslano and zapis:
            raise WynikNierozstrzygniety(
                f"Polecenie „{nazwa}” zostało wysłane do serwera, ale odpowiedź nie dotarła: {opis}. "
                "Serwer mógł je wykonać: sprawdź stan polecenia, zanim cokolwiek powtórzysz.",
                command_id=str(zadanie["command_id"]),
                podmiot=str(zadanie["podmiot"]),
                nazwa=nazwa, kod="okno.wynik_nierozstrzygniety",
            )
        if wyslano:
            raise OknoError(
                f"Połączenie z serwerem zerwało się w trakcie „{zadanie['op']}”: {opis}. "
                "Nic nie zostało zmienione, operację można powtórzyć.",
                wyslano=True, kod="okno.brak_polaczenia",
            )
        raise OknoError(
            f"Nie połączono z serwerem: {opis}. Nic nie zostało wykonane.", wyslano=False, kod="okno.brak_polaczenia"
        )

    def _odbierz(
        self, strumien: IO[bytes], op: str, zadanie: dict[str, Any], cel: Path | None, odebrano: list[int]
    ) -> dict[str, Any]:
        """Czyta nagłówek i, gdy jest, bajty pliku do `cel`. Liczbę odebranych
        bajtów dolicza do `odebrano[0]`; przy niepełnej albo złej odpowiedzi
        podnosi `_Zerwanie`."""
        try:
            linia = strumien.readline(LIMIT_NAGLOWKA + 1)
        except (OSError, ValueError) as blad:
            raise _Zerwanie("połączenie zerwane przed nagłówkiem odpowiedzi") from blad
        odebrano[0] += len(linia)
        if not linia:
            raise _Zerwanie("brak odpowiedzi serwera") from None
        if len(linia) > LIMIT_NAGLOWKA or not linia.endswith(b"\n"):
            raise _Zerwanie("odpowiedź urwana albo za duża") from None
        try:
            naglowek = kodek.z_json(linia.decode("utf-8"))
        except (UnicodeDecodeError, KodekZdalnyError, RecursionError) as blad:
            raise _Zerwanie(f"odpowiedź uszkodzona ({nazwa_bledu(blad)})") from blad
        if not isinstance(naglowek, dict) or not isinstance(naglowek.get("ok"), bool) or naglowek.get("op", op) != op:
            raise _Zerwanie("odpowiedź ma zły kształt") from None
        if "command_id" in zadanie and naglowek["ok"] and naglowek.get("command_id") != zadanie["command_id"]:
            raise _Zerwanie("odpowiedź dotyczy innego polecenia") from None
        if not naglowek["ok"]:
            if not isinstance(naglowek.get("kod"), str) or not isinstance(naglowek.get("wyjatek"), BaseException):
                raise _Zerwanie("odpowiedź odmowy ma zły kształt") from None
            return naglowek
        if op in ("kopia", "plik"):
            if cel is None:
                raise _Zerwanie("odpowiedź z plikiem bez miejsca docelowego") from None
            sha = naglowek.get("sha256")
            rozmiar = naglowek.get("rozmiar")
            if (
                not isinstance(sha, str)
                or isinstance(rozmiar, bool)
                or not isinstance(rozmiar, int)
                or not 0 <= rozmiar <= LIMIT_PLIKU
            ):
                raise _Zerwanie("odpowiedź ma zły opis pliku") from None
            skrot = hashlib.sha256()
            zostalo = rozmiar
            with cel.open("wb") as plik:
                while zostalo > 0:
                    try:
                        kawalek = strumien.read(min(_KAWALEK, zostalo))
                    except (OSError, ValueError) as blad:
                        raise _Zerwanie("plik urwany w trakcie pobierania") from blad
                    if not kawalek:
                        raise _Zerwanie("plik urwany w trakcie pobierania") from None
                    odebrano[0] += len(kawalek)
                    skrot.update(kawalek)
                    plik.write(kawalek)
                    zostalo -= len(kawalek)
            if skrot.hexdigest() != sha:
                raise _Zerwanie("plik uszkodzony: suma SHA-256 nie zgadza się z nagłówkiem") from None
        return naglowek

    @staticmethod
    def _odmowa(naglowek: dict[str, Any]) -> None:
        kod = naglowek["kod"]
        wyjatek = naglowek["wyjatek"]
        if kod == "wyjatek":
            raise wyjatek
        raise OdmowaSerweraError(kod, str(wyjatek))

    # --- operacje -----------------------------------------------------------

    def _zgodnosc(self) -> dict[str, Any]:
        return {
            "wersja_programu": __version__,
            "migracje": _migracje_programu(),
            "skrot_rejestru": kodek.skrot_rejestru(),
        }

    def wersja(self) -> dict[str, Any]:
        """Wersja programu, migracje i skrót rejestru kodeka serwera, tak jak je podał.

        Diagnostyka ręczna: w produkcji nie ma wywołań. Rozjazd kompilacji
        odrzuca serwer przy `kopia` i `wykonaj`. Skrót bywa `None`, gdy
        serwer jest starszy niż to pole."""
        naglowek = self._rozmowa(
            {"op": "wersja"}, nazwa="-", limit_s=self._limity.odpowiedz_s, zapis=False
        )
        return {
            "wersja_programu": naglowek["wersja_programu"],
            "migracje": naglowek["migracje"],
            "skrot_rejestru": naglowek.get("skrot_rejestru"),
        }

    def podmioty(self) -> Any:
        """Podmioty rejestru serwera (jak `pobierz_podmioty_rejestru`)."""
        naglowek = self._rozmowa({"op": "podmioty"}, nazwa="-", limit_s=self._limity.odpowiedz_s, zapis=False)
        return naglowek["wynik"]

    def stan(self, podmiot: str, command_id: str) -> dict[str, Any]:
        """Stan polecenia o danym `command_id`: `stan` (`brak`, `w_toku`,
        `zakonczone`) i `wpisy` dziennika serwera z tym identyfikatorem."""
        naglowek = self._rozmowa(
            {"op": "stan", "podmiot": podmiot, "command_id": command_id},
            nazwa="-",
            limit_s=self._limity.odpowiedz_s,
            zapis=False,
        )
        return {"stan": naglowek["stan"], "wpisy": naglowek["wpisy"]}

    def wykonaj(
        self,
        podmiot: str,
        nazwa: str,
        argumenty: tuple[Any, ...] | list[Any] = (),
        nazwane: Mapping[str, Any] | None = None,
        *,
        powod: str,
        wersja_kopii: str | None = None,
        potwierdzenie: bool = False,
        command_id: str | None = None,
    ) -> Any:
        """Wykonuje na serwerze adapter z `ZAPISY` albo `ODCZYTY_SERWERA`.

        Adapter spoza tych list (też odczyt lokalny) to odmowa w oknie
        (`OknoError` z kodem `okno.adapter_poza_listami`), bez łączenia z serwerem. Zapis
        wymaga `wersja_kopii` (znacznik kopii, na której użytkownik zdecydował).
        `potwierdzenie` idzie do serwera dokładnie takie, jakie poda
        wywołujący; klient go nie ustawia. `command_id` bez podania to nowy
        UUID; po `WynikNierozstrzygniety` ten sam `command_id` służy do `stan`."""
        rodzaj = zdalne.rodzaj_wywolania(nazwa)
        if rodzaj == "odczyt_lokalny":
            raise OknoError(
                f"Adapter „{nazwa}” okno liczy na lokalnej kopii, nie wysyła go na serwer.", kod="okno.adapter_poza_listami"
            )
        zapis = rodzaj == "zapis"
        if zapis and not (isinstance(wersja_kopii, str) and wersja_kopii):
            raise ValueError(f"Zapis „{nazwa}” wymaga znacznika kopii (wersja_kopii).")
        if not isinstance(potwierdzenie, bool):
            raise TypeError("Potwierdzenie musi być wartością logiczną.")
        identyfikator = command_id if command_id is not None else str(uuid.uuid4())
        zadanie = {
            "op": "wykonaj",
            "podmiot": podmiot,
            "nazwa": nazwa,
            "argumenty": list(argumenty),
            "nazwane": dict(nazwane) if nazwane is not None else {},
            "command_id": identyfikator,
            "wersja_kopii": wersja_kopii or "",
            "powod": powod,
            "potwierdzenie": potwierdzenie,
            **self._zgodnosc(),
        }
        naglowek = self._rozmowa(
            zadanie,
            nazwa=nazwa,
            limit_s=self._limity.zapis_s if zapis else self._limity.odpowiedz_s,
            zapis=zapis,
        )
        return naglowek["wynik"]

    def pobierz_plik(self, podmiot: str, sciezka_serwera: str, katalog: Path) -> Path:
        """Pobiera plik serwera (z katalogów danych podmiotu) do `katalog`
        i oddaje ścieżkę. Plik powstaje pod nazwą z serwera dopiero po
        sprawdzeniu SHA-256 (podmiana atomowa)."""
        katalog.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=katalog, prefix="pobieranie-") as tymczasowy:
            plik = Path(tymczasowy) / "plik"
            naglowek = self._rozmowa(
                {"op": "plik", "podmiot": podmiot, "plik": sciezka_serwera},
                nazwa="-",
                limit_s=self._limity.kopia_s,
                zapis=False,
                cel=plik,
            )
            nazwa = Path(str(naglowek.get("nazwa", ""))).name
            if not nazwa or nazwa in (".", ".."):
                raise OknoError("Serwer nie podał nazwy pliku.", wyslano=True, kod="okno.brak_polaczenia")
            cel = katalog / nazwa
            try:
                plik.replace(cel)
            except OSError as blad:
                # Plik docelowy bywa otwarty w innym programie; wtedy podmiana się nie udaje, a użytkownik musi wiedzieć który.
                raise OknoError(
                    f"Nie zapisano pliku {cel}: zamknij go w programie, który go otworzył, i pobierz ponownie ({blad}).",
                    wyslano=True,
                    kod="okno.plik_zajety",
                ) from blad
        return cel

    def pobierz_kopie(
        self, podmiot: str, *, check_same_thread: bool = True
    ) -> sesja.KopiaDoOdczytu:
        """Pobiera kopię ksiąg podmiotu i otwiera ją tylko do odczytu
        (`sesja.otworz_kopie_do_odczytu`). Poprzednia kopia zostaje, gdy nowa
        nie przejdzie sprawdzeń. Na Windows poprzednie połączenie z kopią
        trzeba zamknąć przed wywołaniem."""
        start = time.monotonic()
        katalog = self._ustawienia.katalog_kopii
        katalog.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=katalog, prefix="pobieranie-") as tymczasowy:
            plik = Path(tymczasowy) / "kopia.sqlite3"
            naglowek = self._rozmowa(
                {"op": "kopia", "podmiot": podmiot, **self._zgodnosc()},
                nazwa="-",
                limit_s=self._limity.kopia_s,
                zapis=False,
                cel=plik,
            )
            otwarta = sesja.otworz_kopie_do_odczytu(
                self._cfg,
                entity_id=podmiot,
                plik_kopii=plik,
                naglowek=naglowek,
                check_same_thread=check_same_thread,
            )
        log.info("zdalny: kopia, pobranie i otwarcie %.3f s, %d B", time.monotonic() - start, naglowek["rozmiar"])
        return otwarta
