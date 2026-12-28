"""Zapis wybranych pól `config.toml` z ekranu, strony i CLI ustawień firmy.

Plik należy do właściciela: komentarze, kolejność sekcji i końce wierszy
zostają takie, jakie były. Zmienia się tylko wiersze podanych pól (tomlkit).
Program zapisuje wyłącznie pola z `POLA_EDYTOWALNE`, a każdy zapis przechodzi
przez sprawdzenie skrótu pliku (czy nikt nie zmienił go po otwarciu ekranu)
i przez wczytanie nowej treści jako konfiguracji, zanim zastąpi plik.
Poprzednia treść zostaje w `<nazwa>.poprzedni`."""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
import tomllib
import uuid
from collections.abc import Mapping
from datetime import date
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core.pliki import zapisz_atomowo

#: Pola, które program zapisuje w `config.toml`, z typem wartości. Nic spoza tej listy nie jest zapisywane:
#: NIP, sekrety, ścieżki i sekcje z narzędziami zostają do ręcznej edycji.
POLA_EDYTOWALNE: dict[str, type] = {
    "firma.nazwa": str,
    "firma.regon": str,
    "firma.adres": str,
    "firma.pkd": str,
    "dzialalnosc.status_vat": str,
    "jpk.kod_urzedu_skarbowego": str,
    "podatnik.email": str,
    "spolka.email": str,
    "dzialalnosc.data_zakonczenia": date,
}


def _skrot_bajtow(bajty: bytes) -> str:
    return hashlib.sha256(bajty).hexdigest()


def skrot_configu(plik: Path) -> str:
    """SHA-256 bajtów pliku. Ekran zapamiętuje go przy otwarciu i podaje z zapisem, a zapis go sprawdza."""
    try:
        bajty = plik.read_bytes()
    except OSError as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: {blad.strerror or blad}.", kod="konfiguracja.nieczytelny"
        ) from blad
    return _skrot_bajtow(bajty)


def zapisz_pola(plik: Path, zmiany: Mapping[str, str | date], *, oczekiwany_skrot: str) -> str:
    """Zapisuje `zmiany` do `plik` i zwraca skrót nowej treści.

    Kolejność odmów jest częścią kontraktu: najpierw pole spoza listy albo zły typ, potem zmieniony plik,
    potem treść, która nie daje się odczytać. Dopiero wtedy idzie zapis, a każda odmowa zostawia plik i jego
    kopię bez zmian."""
    for klucz, wartosc in zmiany.items():
        typ = POLA_EDYTOWALNE.get(klucz)
        if typ is None or not isinstance(wartosc, typ):
            raise KonfiguracjaError(
                f"Pola {klucz} program nie zmienia. Zmień je w pliku {plik}.", kod="konfiguracja.pole_niedozwolone"
            )

    try:
        bajty = plik.read_bytes()
    except OSError as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: {blad.strerror or blad}.", kod="konfiguracja.nieczytelny"
        ) from blad
    if _skrot_bajtow(bajty) != oczekiwany_skrot:
        raise KonfiguracjaError(
            "Plik ustawień zmienił się od otwarcia ekranu. Otwórz ekran ponownie i popraw dane.",
            kod="konfiguracja.plik_zmieniony",
        )

    try:
        tekst = bajty.decode("utf-8")
        dokument = tomlkit.parse(tekst)
    except (UnicodeDecodeError, TOMLKitError) as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: plik nie jest poprawnym TOML ({blad}). "
            "Popraw go w tym miejscu i uruchom program ponownie.",
            kod="konfiguracja.zly_toml",
        ) from blad

    for klucz, wartosc in zmiany.items():
        sekcja, pole = klucz.split(".")
        if sekcja not in dokument:
            dokument.add(sekcja, tomlkit.table())
        tabela = dokument[sekcja]
        typ = POLA_EDYTOWALNE[klucz]
        if pole in tabela and not isinstance(tabela[pole], typ):
            # Wartość w pliku ma inny typ niż pole. Program nie zgaduje, czym ją zastąpić.
            raise KonfiguracjaError(
                f"Pola {klucz} program nie zmienia. Zmień je w pliku {plik}.", kod="konfiguracja.pole_niedozwolone"
            )
        tabela[pole] = wartosc

    nowy_tekst = dokument.as_string()
    if b"\r\n" in bajty and bajty.count(b"\n") == bajty.count(b"\r\n"):
        # Dopisane wiersze biorą styl pliku, a nie LF z tomlkit.
        nowy_tekst = nowy_tekst.replace("\r\n", "\n").replace("\n", "\r\n")
    nowe_bajty = nowy_tekst.encode("utf-8")
    nip = tomllib.loads(tekst).get("firma", {}).get("nip")

    try:
        _sprawdz_nowa_tresc(plik, nowe_bajty, nip)
        tryb = stat.S_IMODE(plik.stat().st_mode)
        zapisz_atomowo(plik.with_name(plik.name + ".poprzedni"), bajty)
        zapisz_atomowo(plik, nowe_bajty)
        os.chmod(plik, tryb)
    except OSError as blad:
        raise KonfiguracjaError(
            f"Nie mogę zapisać pliku {plik}: {blad.strerror or blad}. Nic nie zostało zmienione.",
            kod="konfiguracja.zapis_pliku",
        ) from blad
    return _skrot_bajtow(nowe_bajty)


def _sprawdz_nowa_tresc(plik: Path, nowe_bajty: bytes, nip: object) -> None:
    """Wczytuje nowa tresc jako konfiguracje z pliku roboczego obok `config.toml` i odrzuca zmiane NIP-u.

    Plik roboczy znika zawsze, takze przy odmowie."""
    roboczy = plik.parent / f".config.sprawdzenie.{uuid.uuid4().hex}.toml"
    try:
        with roboczy.open("xb") as f:
            f.write(nowe_bajty)
        nowa = core_config.wczytaj(sciezka_config=roboczy)
        if nowa.firma_nip != nip:
            raise KonfiguracjaError(
                f"Zapis zmieniłby NIP firmy w pliku {plik}. Nic nie zostało zmienione.",
                kod="konfiguracja.nip_zmieniony",
            )
    finally:
        with contextlib.suppress(OSError):
            roboczy.unlink(missing_ok=True)

