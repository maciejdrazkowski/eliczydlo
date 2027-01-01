"""Hasła z `secrets.toml` szyfrowane DPAPI konta Windows.

Wpis to `<nazwa>_dpapi` z szyfrogramem w base64, np. `haslo_p12_prod_dpapi` albo `haslo_smtp_dpapi`.
Szyfrogram wiąże się z kontem Windows, które go zapisało, więc kopia `secrets.toml` bez tego konta jest bezużyteczna.
Program nie zapisuje `secrets.toml` sam: plik należy do właściciela i zawiera sekrety niezwiązane z programem.
"""

from __future__ import annotations

import base64
import ctypes
import sys
import tomllib
from ctypes import wintypes
from pathlib import Path

from eliczydlo.silnik.odmowa import Odmowa


class _BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def odczytaj(plik: Path, nazwa: str) -> bytes:
    """Hasło `nazwa` z `secrets.toml` (`plik`), odszyfrowane DPAPI."""
    klucz = f"{nazwa}_dpapi"
    szyfrogramy = _szyfrogramy(plik, klucz)
    if not szyfrogramy:
        raise Odmowa(
            kod="sekrety.brak_wpisu",
            komunikat=f"W {plik.name} nie ma wpisu {klucz}.",
            co_dalej=f"Dopisz wpis {klucz} z szyfrogramem DPAPI do {plik.name}.",
        )
    if len(szyfrogramy) > 1:
        # Dwa wpisy o tej samej nazwie w różnych sekcjach: nie wiadomo, który jest aktualny.
        raise Odmowa(
            kod="sekrety.wpis_niejednoznaczny",
            komunikat=f"W {plik.name} wpis {klucz} występuje w kilku sekcjach.",
            co_dalej=f"Zostaw w {plik.name} jeden wpis {klucz}.",
        )
    return odszyfruj(szyfrogramy[0])


def _szyfrogramy(plik: Path, klucz: str) -> list[str]:
    try:
        with plik.open("rb") as f:
            dane = tomllib.load(f)
    except tomllib.TOMLDecodeError as blad:
        # Treść błędu TOML nie zawiera wartości, więc komunikat nie ujawnia sekretu.
        raise Odmowa(
            kod="sekrety.secrets_toml_nieczytelny",
            komunikat=f"Nie da się odczytać {plik.name}: {blad}",
            co_dalej=f"Popraw składnię pliku {plik.name}.",
        ) from blad
    tabele: list[dict[str, object]] = [dane, *(t for t in dane.values() if isinstance(t, dict))]
    wynik: list[str] = []
    for tabela in tabele:
        wartosc = tabela.get(klucz)
        if isinstance(wartosc, str):
            wynik.append(wartosc)
    return wynik


def odszyfruj(szyfrogram_b64: str) -> bytes:
    """Odwrotność szyfrowania DPAPI. Działa tylko na Windows, na innych systemach odmawia."""
    if sys.platform != "win32":
        raise Odmowa(
            kod="sekrety.dpapi_nie_windows",
            komunikat=f"DPAPI działa wyłącznie na Windows, a program działa na {sys.platform!r}. Sekretu zaszyfrowanego DPAPI nie da się tu odczytać.",
            co_dalej="Odczytaj sekret na koncie Windows, na którym go zapisano, albo wybierz inne [sekrety] zrodlo.",
        )
    try:
        szyfrogram = base64.b64decode(szyfrogram_b64, validate=True)
    except ValueError as blad:
        raise Odmowa(
            kod="sekrety.dpapi_nieczytelny",
            komunikat="Szyfrogram w secrets.toml nie jest poprawnym base64.",
            co_dalej="Wpisz hasło ponownie z niezależnej kopii.",
        ) from blad
    bufor = ctypes.create_string_buffer(szyfrogram, len(szyfrogram))
    wejscie = _BLOB(len(szyfrogram), ctypes.cast(bufor, ctypes.POINTER(ctypes.c_char)))
    wyjscie = _BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(wejscie), None, None, None, None, 0, ctypes.byref(wyjscie)
    )
    if not ok:
        raise Odmowa(
            kod="sekrety.dpapi_nie_odszyfrowano",
            komunikat=(
                "Windows nie odszyfrował sekretu z secrets.toml. Szyfrogram pochodzi z innego konta albo maszyny, "
                "profil został odtworzony, albo wpis jest uszkodzony."
            ),
            co_dalej="Sekretu nie da się odzyskać z samego szyfrogramu. Wpisz go ponownie z niezależnej kopii.",
        )
    dane = ctypes.string_at(wyjscie.pbData, wyjscie.cbData)
    ctypes.windll.kernel32.LocalFree(wyjscie.pbData)
    return dane


def zaszyfruj(wartosc: str) -> str:
    """Szyfruje hasło DPAPI konta Windows i oddaje szyfrogram w base64, gotowy do wpisu w `secrets.toml`. Działa tylko na Windows."""
    if sys.platform != "win32":
        raise Odmowa(
            kod="sekrety.dpapi_nie_windows",
            komunikat=f"DPAPI działa wyłącznie na Windows, a program działa na {sys.platform!r}. Hasła nie da się tu zaszyfrować.",
            co_dalej="Zaszyfruj hasło na koncie Windows, na którym program będzie działał.",
        )
    dane = wartosc.encode("utf-8")
    bufor = ctypes.create_string_buffer(dane, len(dane))
    wejscie = _BLOB(len(dane), ctypes.cast(bufor, ctypes.POINTER(ctypes.c_char)))
    wyjscie = _BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(wejscie), None, None, None, None, 0, ctypes.byref(wyjscie)
    )
    if not ok:
        raise Odmowa(
            kod="sekrety.dpapi_nie_zaszyfrowano",
            komunikat="Windows nie zaszyfrował hasła DPAPI.",
            co_dalej="Spróbuj ponownie na koncie Windows, na którym program będzie działał.",
        )
    szyfrogram = ctypes.string_at(wyjscie.pbData, wyjscie.cbData)
    ctypes.windll.kernel32.LocalFree(wyjscie.pbData)
    return base64.b64encode(szyfrogram).decode("ascii")
