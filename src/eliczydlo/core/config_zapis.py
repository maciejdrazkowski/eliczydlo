"""Zapis wybranych pól `config.toml` z ekranu, strony i CLI ustawień firmy.

Plik należy do właściciela: komentarze, kolejność sekcji i końce wierszy
zostają takie, jakie były. Zmienia się tylko wiersze podanych pól (tomlkit).
Program zapisuje wyłącznie pola z `POLA_EDYTOWALNE`. Każdy zapis przechodzi
przez sprawdzenie skrótu pliku (czy nikt nie zmienił go po odczytaniu
formularza), przez walidację wartości i przez sprawdzenie nowej treści, zanim
zastąpi plik. Poprzednia treść zostaje w `<nazwa>.poprzedni`, z prawami pliku
oryginalnego."""

from __future__ import annotations

import hashlib
import stat
import tomllib
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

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

#: Pola z regułą wartości: klucz -> (właściwość `Konfiguracja` ją sprawdzająca, opis dozwolonych wartości).
#: Właściwość rzuca `KonfiguracjaError` na wartość spoza reguły, więc regułę ma jedno miejsce w programie.
#: Puste wartości tu nie są sprawdzane: wyczyszczenie pola i jego odmowa należą do miejsca, które je czyta.
_REGULY_WARTOSCI: dict[str, tuple[str, str]] = {
    "firma.regon": ("firma_regon", "9 albo 14 cyfr, bez kresek i spacji"),
    "dzialalnosc.status_vat": ("status_vat", "czynny, niezarejestrowany"),
}


def _skrot_bajtow(bajty: bytes) -> str:
    return hashlib.sha256(bajty).hexdigest()


def _czytaj(plik: Path) -> bytes:
    try:
        return plik.read_bytes()
    except OSError as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: {blad.strerror or blad}.", kod="konfiguracja.nieczytelny"
        ) from blad


_BOM = b"\xef\xbb\xbf"


def _dekoduj(plik: Path, bajty: bytes) -> tuple[str, dict[str, Any]]:
    """Tekst i dane TOML z bajtów pliku. Znacznik BOM (Notatnik, PowerShell) nie jest częścią treści.
    Błąd kodowania albo składni to odmowa z nazwą pliku."""
    try:
        tekst = bajty.decode("utf-8-sig")
        return tekst, tomllib.loads(tekst)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: plik nie jest poprawnym TOML ({blad}). "
            "Popraw go w tym miejscu i uruchom program ponownie.",
            kod="konfiguracja.zly_toml",
        ) from blad


def wczytaj_z_skrotem(plik: Path) -> tuple[dict[str, Any], str]:
    """Dane `config.toml` i skrót JEGO bajtów, z jednego odczytu pliku.

    Formularz bierze z tego obie rzeczy, więc wartości na ekranie i skrót, który
    wróci z zapisem, zawsze opisują tę samą treść."""
    bajty = _czytaj(plik)
    _, dane = _dekoduj(plik, bajty)
    return dane, _skrot_bajtow(bajty)


def skrot_configu(plik: Path) -> str:
    """SHA-256 bajtów pliku. Ekran zapamiętuje go przy odczycie i podaje z zapisem, a zapis go sprawdza."""
    return _skrot_bajtow(_czytaj(plik))


def _sprawdz_wartosci(
    plik: Path, dane_nowe: dict[str, Any], dane_stare: dict[str, Any], zmiany: Mapping[str, str | date]
) -> None:
    """Odmowa przed podmianą pliku: zmiana NIP-u, wartość spoza reguły albo konfiguracja, której nie da się wczytać.

    Wartości sprawdza `Konfiguracja` zbudowana z nowej treści w pamięci. Plik roboczy nie powstaje, więc żadna
    ścieżka pomocnicza nie trafia do komunikatu."""
    if dane_nowe.get("firma", {}).get("nip") != dane_stare.get("firma", {}).get("nip"):
        raise KonfiguracjaError(
            f"Zmiana zmieniłaby NIP firmy w pliku {plik}. Nic nie zostało zmienione.", kod="konfiguracja.nip_zmieniony"
        )
    kandydat = core_config.Konfiguracja(katalog_glowny=plik.parent, dane_surowe=dane_nowe, sciezka_config=plik)
    for klucz, wartosc in zmiany.items():
        regula = _REGULY_WARTOSCI.get(klucz)
        if regula is None or not isinstance(wartosc, str) or wartosc == "":
            continue
        wlasciwosc, dozwolone = regula
        try:
            getattr(kandydat, wlasciwosc)
        except KonfiguracjaError as blad:
            raise KonfiguracjaError(
                f"Pole {klucz}: wartości {wartosc!r} program nie przyjmie. Dozwolone: {dozwolone}. "
                "Nic nie zostało zmienione.",
                kod="konfiguracja.pole_wartosc",
            ) from blad
    core_config.sprawdz_wymagane_sekcje(dane_nowe, plik)


def zapisz_pola(plik: Path, zmiany: Mapping[str, str | date], *, oczekiwany_skrot: str) -> str:
    """Zapisuje `zmiany` do `plik` i zwraca skrót nowej treści.

    Kolejność odmów jest częścią kontraktu: pole spoza listy albo zły typ, potem
    zmieniony plik, potem treść, której nie da się odczytać, potem wartość spoza
    reguły i konfiguracja, która nie wczytałaby się po zmianie. Każda odmowa
    dzieje się przed podmianą pliku, więc plik i jego kopia zostają bez zmian.
    Gdy `config.toml` jest dowiązaniem symbolicznym, zmienia się jego cel."""
    for klucz, wartosc in zmiany.items():
        typ = POLA_EDYTOWALNE.get(klucz)
        if typ is None or not isinstance(wartosc, typ):
            raise KonfiguracjaError(
                f"Pola {klucz} program nie zmienia. Zmień je w pliku {plik}.", kod="konfiguracja.pole_niedozwolone"
            )

    plik = plik.resolve()
    bajty = _czytaj(plik)
    if _skrot_bajtow(bajty) != oczekiwany_skrot:
        raise KonfiguracjaError(
            "Plik ustawień zmienił się od otwarcia ekranu. Otwórz ekran ponownie i popraw dane.",
            kod="konfiguracja.plik_zmieniony",
        )
    tekst, dane_stare = _dekoduj(plik, bajty)
    try:
        dokument = tomlkit.parse(tekst)
    except TOMLKitError as blad:
        raise KonfiguracjaError(
            f"Nie da się odczytać {plik}: plik nie jest poprawnym TOML ({blad}).", kod="konfiguracja.zly_toml"
        ) from blad

    for klucz, wartosc in zmiany.items():
        sekcja, pole = klucz.split(".")
        if sekcja not in dokument:
            dokument.add(sekcja, tomlkit.table())
        tabela = dokument[sekcja]
        if pole in tabela and not isinstance(tabela[pole], POLA_EDYTOWALNE[klucz]):
            # Wartość w pliku ma inny typ niż pole. Program nie zgaduje, czym ją zastąpić.
            raise KonfiguracjaError(
                f"Pola {klucz} program nie zmienia. Zmień je w pliku {plik}.", kod="konfiguracja.pole_niedozwolone"
            )
        tabela[pole] = wartosc

    nowy_tekst = dokument.as_string()
    if b"\r\n" in bajty and bajty.count(b"\n") == bajty.count(b"\r\n"):
        # Dopisane wiersze biorą styl pliku, a nie LF z tomlkit.
        nowy_tekst = nowy_tekst.replace("\r\n", "\n").replace("\n", "\r\n")
    # Zapis oddaje plik w tej samej postaci: BOM, jeśli był, zostaje, a tekst bez BOM dostaje go z powrotem.
    nowe_bajty = (_BOM if bajty.startswith(_BOM) else b"") + nowy_tekst.encode("utf-8")
    _, dane_nowe = _dekoduj(plik, nowe_bajty)
    _sprawdz_wartosci(plik, dane_nowe, dane_stare, zmiany)

    try:
        tryb = stat.S_IMODE(plik.stat().st_mode)
        zapisz_atomowo(plik.with_name(plik.name + ".poprzedni"), bajty, tryb=tryb)
        zapisz_atomowo(plik, nowe_bajty, tryb=tryb)
    except OSError as blad:
        raise KonfiguracjaError(
            f"Nie mogę zapisać pliku {plik}: {blad.strerror or blad}. Nic nie zostało zmienione.",
            kod="konfiguracja.zapis_pliku",
        ) from blad
    return _skrot_bajtow(nowe_bajty)
