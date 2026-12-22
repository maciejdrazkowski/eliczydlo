"""Wspólny kod kroku aktualizacji bazy (`.github/workflows/aktualizacja.yml`).

Moduł działa na interpreterze STAREJ wersji (zasiew, `aktualizacja_zasiej.py`) i NOWEJ
(sprawdzenie, `aktualizacja_sprawdz.py`), więc korzysta wyłącznie z biblioteki standardowej
i nie importuje `eliczydlo`. Obie strony muszą liczyć stan tak samo: zrzut tabel, typy
wartości i odczyt kwot z wyjścia CLI. Zmiana tej logiki zmienia wynik porównania, dlatego
siedzi w jednym miejscu.

Skrypt uruchamiany jako `python src/scripts/...` ma katalog `src/scripts/` na początku
`sys.path`, więc ten moduł importuje się zwykłą nazwą.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

#: Rok obrotowy JDG i spółki na zasiewie (dane fikcyjne, jak w `zrzuty_gui.py`).
ROK = 2026

#: Kwota w wyjściu CLI: `core.kwoty.formatuj_kwote` daje przecinek i dwie cyfry po nim.
_KWOTA_CLI = re.compile(r"-?\d+,\d{2}")
#: Wiersz miesiąca z `kpir/stan.py:formatuj_stan_ksiegi`. Status ma stałą szerokość 10, więc
#: między nim a „przychód=” są spacje w zmiennej liczbie. Kwoty to `Decimal` drukowany wprost.
_WIERSZ_KPIR = re.compile(
    r"^  (\d{4}-\d{2}): (ZAMKNIĘTY|otwarty)\s+przychód=(-?\d+(?:\.\d+)?) zł, koszty=(-?\d+(?:\.\d+)?) zł$"
)
#: Wiersz zestawienia `ksiegi obroty` z `__main__.py:_wiersz_zestawienia`: konto szerokości 20,
#: spacja, nazwa szerokości 40, spacja, potem kwoty. Kwoty nie mają spacji w środku, więc
#: rozdzielamy ogon po białych znakach i liczbę kolumn bierzemy z wiersza RAZEM.
_SZER_KONTO = 20
_SZER_NAZWA = 40
_START_KWOT = _SZER_KONTO + 1 + _SZER_NAZWA + 1
#: Kolumny kwot w kolejności drukowania. Starsza wersja drukuje sześć pierwszych; nowsza dokłada
#: dwie „obroty miesiąca”. Dopuszczone są oba układy, inna liczba kolumn to błąd odczytu.
ETYKIETY_ZESTAWIENIA = (
    "BO Wn",
    "BO Ma",
    "obroty Wn",
    "obroty Ma",
    "saldo Wn",
    "saldo Ma",
    "obroty miesiąca Wn",
    "obroty miesiąca Ma",
)
_UKLADY_ZESTAWIENIA = (6, 8)


def _ogon(tekst: str, dlugosc: int = 600) -> str:
    return tekst[-dlugosc:].strip()


def cudzyslow(nazwa: str) -> str:
    """Identyfikator SQLite w cudzysłowie. Nazwy tabel i kolumn pochodzą z bazy, nie od użytkownika."""
    return '"' + nazwa.replace('"', '""') + '"'


def wartosc_do_json(wartosc: object) -> list[Any]:
    """Typ i tekst wartości SQLite. Typ jest częścią wartości: liczba `1` i tekst `'1'` to różne
    wartości, a `float` idzie przez `repr`, żeby nie zgubić cyfr przy zapisie JSON."""
    if wartosc is None:
        return ["n", None]
    if isinstance(wartosc, int):
        return ["i", str(wartosc)]
    if isinstance(wartosc, float):
        return ["f", repr(wartosc)]
    if isinstance(wartosc, str):
        return ["s", wartosc]
    if isinstance(wartosc, bytes):
        return ["b", wartosc.hex()]
    raise TypeError(f"nieobsługiwany typ wartości SQLite: {type(wartosc).__name__}")


def zrzut_tabel(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Każda tabela bazy (bez `schema_migrations`, którą sprawdza lista zastosowanych): kolumny,
    klucz główny i wszystkie wiersze. Wiersze tabeli z kluczem są posortowane po kluczu, bo
    przebudowy (`CREATE _nowa`, `INSERT SELECT`, `RENAME`) mogą zmienić kolejność rowid.
    Tabela bez klucza dostaje wiersze posortowane po zawartości, czyli porównanie jest po zbiorze."""
    nazwy = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' AND name <> 'schema_migrations' ORDER BY name"
        )
    ]
    wynik: dict[str, dict[str, Any]] = {}
    for nazwa in nazwy:
        info = conn.execute(f"PRAGMA table_info({cudzyslow(nazwa)})").fetchall()
        kolumny = [r[1] for r in info]
        klucz = [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]
        lista = ", ".join(cudzyslow(k) for k in kolumny)
        kolejnosc = ", ".join(cudzyslow(k) for k in klucz) if klucz else "rowid"
        wiersze = [
            [wartosc_do_json(v) for v in r]
            for r in conn.execute(
                f"SELECT {lista} FROM {cudzyslow(nazwa)} ORDER BY {kolejnosc}"
            ).fetchall()
        ]
        if not klucz:
            wiersze.sort(key=lambda w: json.dumps(w, ensure_ascii=False))
        wynik[nazwa] = {"kolumny": kolumny, "klucz": klucz, "wiersze": wiersze}
    return wynik


def zrzut_sekwencji(conn: sqlite3.Connection) -> dict[str, int]:
    """Liczniki AUTOINCREMENT (`sqlite_sequence`). Pusty słownik, gdy tabeli jeszcze nie ma."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    ).fetchone() is None:
        return {}
    return {r[0]: int(r[1]) for r in conn.execute("SELECT name, seq FROM sqlite_sequence")}


def zrzut_zastosowanych(conn: sqlite3.Connection) -> list[str]:
    """Nazwy migracji z `schema_migrations`, posortowane. Pusta lista, gdy tabeli nie ma."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone() is None:
        return []
    return sorted(r[0] for r in conn.execute("SELECT wersja FROM schema_migrations"))


def parsuj_stan_kpir(tekst: str) -> dict[str, Any]:
    """Miesiące z `kpir status` (JDG): status, przychód i koszty miesiąca, jak je drukuje program.
    Linia wyglądająca na wiersz miesiąca, której wzorzec nie pasuje, to błąd, a nie pominięcie:
    cichy pominięcie dałoby pusty wynik po obu stronach i zielone porównanie."""
    miesiace: dict[str, dict[str, str]] = {}
    for linia in tekst.splitlines():
        if not re.match(r"^  \d{4}-\d{2}: ", linia):
            continue
        dopasowanie = _WIERSZ_KPIR.match(linia)
        if dopasowanie is None:
            raise ValueError(f"nierozpoznany wiersz `kpir status`: {linia!r}")
        miesiac = dopasowanie.group(1)
        if miesiac in miesiace:
            raise ValueError(f"miesiąc {miesiac} powtórzony w wyjściu `kpir status`")
        miesiace[miesiac] = {
            "status": dopasowanie.group(2),
            "przychod": dopasowanie.group(3),
            "koszty": dopasowanie.group(4),
        }
    if not miesiace:
        raise ValueError("brak wierszy miesięcy w wyjściu `kpir status`")
    return {"miesiace": miesiace}


def parsuj_obroty(tekst: str) -> dict[str, Any]:
    """Zestawienie `ksiegi obroty` (spółka). Liczba kolumn kwot bierze się z wiersza RAZEM, a każdy
    wiersz konta musi mieć tyle samo kwot. Kwoty zostają tekstem; porównanie zamienia je na `Decimal`.

    Układ z `_wiersz_zestawienia` jest tu jawny: konto i nazwa mają stałą szerokość, kwoty idą po
    spacji. Wiersz bez kwot (nagłówek, tytuł, komunikat, wiersz kontroli) jest pomijany; wiersz
    z kwotami, którego liczba kolumn nie pasuje do układu, to błąd."""
    wiersze: dict[str, list[str]] = {}
    razem: list[str] | None = None
    for linia in tekst.splitlines():
        if len(linia) <= _START_KWOT:
            continue
        kwoty = linia[_START_KWOT:].split()
        if not kwoty or not all(_KWOTA_CLI.fullmatch(k) for k in kwoty):
            continue
        konto = linia[:_SZER_KONTO].strip()
        if not konto:
            continue
        if len(kwoty) not in _UKLADY_ZESTAWIENIA:
            raise ValueError(f"wiersz {konto} ma {len(kwoty)} kwot, znane układy to {_UKLADY_ZESTAWIENIA}")
        if konto == "RAZEM":
            razem = kwoty
        else:
            if konto in wiersze:
                raise ValueError(f"konto {konto} powtórzone w zestawieniu `ksiegi obroty`")
            wiersze[konto] = kwoty
    if razem is None:
        raise ValueError("brak wiersza RAZEM w zestawieniu `ksiegi obroty`")
    liczba = len(razem)
    for konto, kwoty in wiersze.items():
        if len(kwoty) != liczba:
            raise ValueError(f"konto {konto} ma {len(kwoty)} kwot, RAZEM ma {liczba}")
    return {"kolumny": list(ETYKIETY_ZESTAWIENIA[:liczba]), "wiersze": wiersze, "razem": razem}


def stan_ksiag_cli(
    python: str, konfiguracja: Path, katalog: Path, podmiot: str, okres: int | None
) -> dict[str, Any]:
    """Odczyt stanu ksiąg przez CLI wersji, której interpreter to `python`.

    JDG: `kpir status` (przychód i koszty miesięczne, z których liczy się narastająco).
    Spółka: `ksiegi obroty` dla okresu obrotowego.

    Kod wyjścia sprawdzany jest PRZED parsowaniem. Odmowa CLI (np. `obroty` z niezgodnym
    zestawieniem, błąd bazy) wraca jako `blad` z kodem i końcówką stderr, a nie jako wyjątek
    parsera. Wynik zawsze ma klucze `rc`, `dane`, `blad`; `blad` to None tylko przy sukcesie."""
    if podmiot == "jdg":
        argv = ["kpir", "status", "--rok", str(ROK)]
    elif podmiot == "spolka":
        if okres is None:
            raise ValueError("spółka wymaga id okresu obrotowego")
        argv = ["ksiegi", "obroty", "--okres", str(okres)]
    else:
        raise ValueError(f"nieznany podmiot: {podmiot!r}")
    polecenie = [python, "-m", "eliczydlo", "--config", str(konfiguracja), *argv]
    srodowisko = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    wynik = subprocess.run(
        polecenie,
        cwd=katalog,
        env=srodowisko,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if wynik.returncode != 0:
        return {
            "rc": wynik.returncode,
            "dane": None,
            "blad": f"CLI `{' '.join(argv)}` zwraca kod {wynik.returncode}; stderr: {_ogon(wynik.stderr)}; "
            f"stdout: {_ogon(wynik.stdout)}",
        }
    try:
        dane = parsuj_stan_kpir(wynik.stdout) if podmiot == "jdg" else parsuj_obroty(wynik.stdout)
    except ValueError as exc:
        return {
            "rc": 0,
            "dane": None,
            "blad": f"nie da się odczytać wyjścia `{' '.join(argv)}`: {exc}; stdout: {_ogon(wynik.stdout)}",
        }
    return {"rc": 0, "dane": dane, "blad": None}


def zapisz_json(sciezka: Path, dane: object) -> None:
    sciezka.write_text(json.dumps(dane, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def czytaj_json(sciezka: Path) -> Any:
    return json.loads(sciezka.read_text(encoding="utf-8"))
