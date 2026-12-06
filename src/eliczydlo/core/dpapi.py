
"""DPAPI: szyfrowanie sekretów kluczem konta Windows.

Hasło do pliku `.p12` z certyfikatem KSeF jest w tym module szyfrowane
kluczem konta Windows zamiast leżeć jawnym tekstem w `secrets.toml`.
Katalog sekretów jest poza repo, ale to chroni
tylko przed przypadkowym commitem — nie przed kimkolwiek, kto ten plik
przeczyta: kopią zapasową, indeksem wyszukiwania, procesem
synchronizującym katalog domowy.

`CryptProtectData` wiąże szyfrogram z kontem użytkownika Windows.
Przeniesiony na inną maszynę albo odczytany z innego konta nie odszyfruje
się wcale — co jest tu zaletą, nie wadą: kopia `secrets.toml` bez konta
właściciela jest bezużyteczna.

## Czego to NIE daje

Nie chroni przed kodem działającym NA TYM koncie — złośliwy proces
uruchomiony jako ten sam użytkownik odszyfruje to samo, co ten program.
DPAPI podnosi poprzeczkę z „przeczytaj plik" do „wykonaj kod jako ten
użytkownik", nie dalej.

Nie chroni też przed utratą profilu: przy przeinstalowaniu Windows albo
resecie hasła przez administratora klucz DPAPI przepada razem z profilem
i szyfrogram jest nie do odzyskania. Hasło do `.p12` MUSI więc mieć
niezależną kopię poza tą maszyną.

## Budowa szyfrogramu

DPAPI dokłada do szyfrogramu własny kod integralności: podmiana jednego
bajtu kończy się odmową `CryptUnprotectData`, więc moduł nie dokłada
własnej sumy kontrolnej. Znaczniki czasu i entropia dodatkowa
(`pOptionalEntropy`) nie są używane — szyfrogram jest zapisywany w base64
w `secrets.toml`, a jedynym sekretem wiążącym pozostaje konto Windows.
"""

from __future__ import annotations

from eliczydlo.bledy import SekretyError

import base64
import ctypes
import sys
from ctypes import wintypes
from typing import Any


class _BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dostepne() -> bool:
    """DPAPI jest interfejsem Windows — na innych systemach nie istnieje."""
    return sys.platform == "win32"


def _windll() -> Any:
    """`ctypes.windll`, dostępne wyłącznie na Windows.

    Typeshed deklaruje `windll` pod `sys.platform == "win32"`, więc mypy
    na serwerze (Linux, bramka bez PySide6) widziałby pięć
    błędów `attr-defined`. Wołający są za `_wymagaj_windows`, więc w
    runtime atrybut zawsze istnieje."""
    return getattr(ctypes, "windll")


def _wymagaj_windows() -> None:
    if not dostepne():
        raise SekretyError(
            "DPAPI jest dostępne wyłącznie na Windows, a program działa na "
            f"{sys.platform!r}. Sekret zaszyfrowany DPAPI nie da się tu odczytać.", kod="sekrety.dpapi"
        )


def _do_blob(dane: bytes) -> tuple[_BLOB, ctypes.Array[ctypes.c_char]]:
    # Bufor musi przeżyć wywołanie — zwracamy go razem ze strukturą, żeby
    # odśmiecacz nie zwolnił go w międzyczasie.
    bufor = ctypes.create_string_buffer(dane, len(dane))
    blob = _BLOB(len(dane), ctypes.cast(bufor, ctypes.POINTER(ctypes.c_char)))
    return blob, bufor


def _z_blob_i_zwolnij(blob: _BLOB) -> bytes:
    dane = ctypes.string_at(blob.pbData, blob.cbData)
    _windll().kernel32.LocalFree(blob.pbData)
    return dane


def zaszyfruj(jawne: bytes) -> str:
    """Szyfruje kluczem konta Windows. Zwraca base64 do zapisu w TOML."""
    _wymagaj_windows()
    wejscie, _bufor = _do_blob(jawne)
    wyjscie = _BLOB()
    ok = _windll().crypt32.CryptProtectData(
        ctypes.byref(wejscie), None, None, None, None, 0, ctypes.byref(wyjscie)
    )
    if not ok:
        raise SekretyError(
            "CryptProtectData nie powiodło się "
            f"(kod {_windll().kernel32.GetLastError()}).", kod="sekrety.dpapi"
        )
    return base64.b64encode(_z_blob_i_zwolnij(wyjscie)).decode("ascii")


def odszyfruj(szyfrogram_b64: str) -> bytes:
    """Odwrotność `zaszyfruj`. Podnosi `SekretyError`, jeżeli szyfrogram nie
    należy do tego konta Windows albo został uszkodzony."""
    _wymagaj_windows()
    try:
        szyfrogram = base64.b64decode(szyfrogram_b64, validate=True)
    except Exception as blad:
        raise SekretyError(f"Szyfrogram nie jest poprawnym base64: {blad}", kod="sekrety.dpapi") from blad

    wejscie, _bufor = _do_blob(szyfrogram)
    wyjscie = _BLOB()
    ok = _windll().crypt32.CryptUnprotectData(
        ctypes.byref(wejscie), None, None, None, None, 0, ctypes.byref(wyjscie)
    )
    if not ok:
        raise SekretyError(
            "CryptUnprotectData nie powiodło się (kod "
            f"{_windll().kernel32.GetLastError()}).\n"
            "Najczęstsze przyczyny: szyfrogram pochodzi z innego konta Windows "
            "albo z innej maszyny, profil użytkownika został odtworzony na nowo, "
            "albo wpis w secrets.toml jest uszkodzony.\n"
            "Sekretu NIE DA SIĘ odzyskać z samego szyfrogramu — trzeba wpisać "
            "go ponownie z niezależnej kopii.", kod="sekrety.dpapi"
        )
    return _z_blob_i_zwolnij(wyjscie)
