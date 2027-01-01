"""Adapter kopii zdalnej przez zewnętrzny program rclone.

Program uruchamiamy bez powłoki, z listą argumentów. Wysyłka to `rclone copy`, a dopiero po niej
sprawdzenie: `rclone cryptcheck` dla remote typu crypt, `rclone check` dla zwykłego remote.
Sukces dopiero po obu. Nigdy `sync` ani `delete`.

Typ remote bierze się z `rclone listremotes --long`, więc config nie ma osobnego pola na crypt.
Komunikaty błędów nie zawierają wyjścia rclone, bo mogłoby w nim być coś z configu rclone.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from eliczydlo.silnik.porty import BladKopii, CelKopii

#: Program rclone z PATH. Nazwy nie ma w configu, bo program nie dostał na nią pola.
DOMYSLNY_PROGRAM = "rclone"
#: Limit czasu na `listremotes`. Nie zależy od wysyłki, więc nie dostaje `limit_s`.
LIMIT_LISTY_S = 60
#: Kod wyjścia `rclone check` i `cryptcheck` dla niezgodności. Każdy inny błąd to nieudane sprawdzenie.
KOD_NIEZGODNOSCI = 1
#: Stderr rclone nie trafia do komunikatu, bo może zawierać konfigurację. Podpowiedź można sprawdzić bez niego.
_PODPOWIEDZ_CEL = "Sprawdź wolne miejsce w celu i dostęp do niego."

class KopiaRclone:
    """Port `PortKopiiZdalnej` przez program rclone."""

    def __init__(self, program: str = DOMYSLNY_PROGRAM) -> None:
        self._program = program

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        if tylko is not None and not (lokalny / tylko).is_file():
            # Program rclone z filtrem na plik, którego nie ma, nie musi zgłosić błędu. Sprawdzamy więc przed nim.
            raise BladKopii(
                "kopia.brak_pliku",
                f"Pliku {tylko} nie ma w katalogu kopii. Wysyłka odmówiona, żeby nie zgłosić pustej kopii jako "
                "wysłanej. Sprawdź, czy kopia lokalna istnieje, i ponów wysyłkę.",
            )
        nazwa = _nazwa_remote(cel)
        typy = self._typy_remote()
        if nazwa not in typy:
            raise BladKopii(
                "cel.brak_remote",
                f"Remote {nazwa} celu {cel.nazwa} nie jest skonfigurowany w rclone. Wysyłka odmówiona.",
            )
        typ = typy[nazwa]
        if cel.szyfrowanie_wymagane and typ != "crypt":
            raise BladKopii(
                "cel.nie_crypt",
                f"Remote {nazwa} celu {cel.nazwa} ma typ {typ}, a nie crypt, więc kopia nie byłaby "
                "szyfrowana. Wysyłka odmówiona przed kopiowaniem.",
            )
        docelowa = _sciezka_zdalna(cel.sciezka, zdalny)
        filtr = ["--include", tylko] if tylko else []
        kopiuj = self._uruchom([self._program, "copy", str(lokalny), docelowa, *filtr], limit_s, "kopiowanie")
        if kopiuj.returncode != 0:
            raise BladKopii(
                "rclone.kopiowanie",
                f"rclone copy do {docelowa} zakończył się kodem {kopiuj.returncode}. Kopia nie doszła do celu. "
                f"{_PODPOWIEDZ_CEL}",
            )
        polecenie = "cryptcheck" if typ == "crypt" else "check"
        sprawdz = self._uruchom(
            [self._program, polecenie, "--one-way", str(lokalny), docelowa, *filtr],
            limit_s,
            "sprawdzenie",
        )
        if sprawdz.returncode == KOD_NIEZGODNOSCI:
            raise BladKopii(
                "rclone.niezgodnosc",
                f"Sprawdzenie po wysyłce dla {docelowa} wykryło niezgodność. Kopia NIE jest zweryfikowana.",
            )
        if sprawdz.returncode != 0:
            raise BladKopii(
                "rclone.sprawdzenie",
                f"Nie udało się sprawdzić kopii w {docelowa} (kod {sprawdz.returncode}). "
                f"Kopia NIE jest zweryfikowana. {_PODPOWIEDZ_CEL}",
            )

    def _typy_remote(self) -> dict[str, str]:
        """Nazwa remote (bez `:`) i jego typ, np. `{"gdrive-crypt": "crypt"}`."""
        wynik = self._uruchom([self._program, "listremotes", "--long"], LIMIT_LISTY_S, "listremotes")
        if wynik.returncode != 0:
            raise BladKopii(
                "rclone.lista",
                f"rclone listremotes zakończył się kodem {wynik.returncode}. Wysyłka odmówiona. {_PODPOWIEDZ_CEL}",
            )
        typy: dict[str, str] = {}
        for linia in wynik.stdout.splitlines():
            nazwa, _, reszta = linia.strip().partition(":")
            if nazwa:
                typy[nazwa] = (reszta.split() or [""])[0]
        return typy

    def _uruchom(self, argumenty: list[str], limit_s: int, etap: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                argumenty, capture_output=True, text=True, timeout=limit_s, check=False
            )
        except FileNotFoundError as blad:
            raise BladKopii(
                "rclone.brak",
                f"Nie znaleziono programu {self._program}. Zainstaluj rclone albo dodaj go do PATH.",
            ) from blad
        except OSError as blad:
            raise BladKopii(
                "rclone.brak",
                f"Nie można uruchomić programu {self._program}: {blad.strerror or blad}.",
            ) from blad
        except subprocess.TimeoutExpired as blad:
            raise BladKopii(
                "rclone.czas",
                f"Etap {etap} nie skończył się w ciągu {limit_s} s. Cel jest nieosiągalny albo łącze zerwane.",
            ) from blad


def _nazwa_remote(cel: CelKopii) -> str:
    nazwa, dwukropek, _ = cel.sciezka.partition(":")
    if not dwukropek or not nazwa:
        raise BladKopii(
            "cel.zly",
            f"Cel {cel.nazwa} ma sciezka bez nazwy remote (oczekiwano postaci 'nazwa:').",
        )
    return nazwa


def _sciezka_zdalna(sciezka: str, zdalny: str) -> str:
    korzen = sciezka.rstrip("/")
    return f"{korzen}{zdalny}" if korzen.endswith(":") else f"{korzen}/{zdalny}"
