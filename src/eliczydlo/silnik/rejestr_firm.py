"""Rejestr firm (`podmioty.toml`): czytanie i zapis wpisów, którymi posługują się strona i wiersz poleceń.

Plik czyta i pisze ta funkcja nowego programu, a zapis podmienia cały plik naraz. Stary program ma własny zapis
i czytnik, więc zmiana formatu albo walidacji musi iść w obu miejscach, dopóki stary program istnieje.
Identyfikator firmy to NIP (`entity_id`), a nie `podmiot.id`, bo ten w każdej bazie jest równy 1.
Moduł nie zależy od strony, żeby wiersz poleceń mógł dopisać firmę tą samą funkcją.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from eliczydlo.silnik.odmowa import Odmowa

NAZWA_REJESTRU = "podmioty.toml"


_NAGLOWEK_REJESTRU = """\
# Rejestr podmiotów znanych programowi eliczydlo.
#
# `config` to ścieżka do config.toml podmiotu. Wszystko pozostałe (baza, eksport,
# katalog sekretów) wynika z tego configu, nie z tego pliku.
"""


@dataclass(frozen=True, slots=True)
class WpisFirmy:
    id: str; nazwa: str; config: Path  # id = NIP z podmioty.toml


def dopisz_firme(rejestr: Path, wpis: WpisFirmy) -> None:
    """Dopisuje firmę do rejestru. Ten sam NIP ani ten sam config nie mogą wystąpić dwa razy."""
    if not wpis.config.is_absolute():
        raise ValueError("Config firmy w rejestrze musi mieć ścieżkę bezwzględną.")
    istniejace = wczytaj_rejestr(rejestr)
    for istniejacy in istniejace:
        if istniejacy.id == wpis.id:
            raise _odmowa_juz_w_rejestrze(f"Firma o NIP {wpis.id} jest już w rejestrze.")
        if istniejacy.config == wpis.config:
            raise _odmowa_juz_w_rejestrze(f"Config {wpis.config} jest już w rejestrze.")
    _zapisz(rejestr, (*istniejace, wpis))


def sprawdz_nowy_nip(rejestr: Path, nip: str) -> None:
    """Odmowa, gdy firma o tym NIP już jest w rejestrze. Sprawdza się przed założeniem, bo katalog powstaje wcześniej."""
    if any(wpis.id == nip for wpis in wczytaj_rejestr(rejestr)):
        raise Odmowa(
            kod="strona.nip_w_rejestrze",
            komunikat=f"Firma o NIP {nip} jest już w rejestrze.",
            co_dalej="Otwórz ją z listy firm albo wpisz NIP firmy, której jeszcze nie ma w programie.",
            pole="nip",
        )


def _odmowa_juz_w_rejestrze(komunikat: str) -> Odmowa:
    # Duplikat przychodzi z pola config formularza pierwszego uruchomienia, więc odmowa ma pole jak pozostałe z configu (422)
    return Odmowa(
        kod="strona.firma_juz_w_rejestrze",
        komunikat=komunikat,
        co_dalej="Zostaw jeden wpis na firmę albo popraw istniejący.",
        pole="config",
    )


def _nieczytelny(rejestr: Path, powod: str) -> Odmowa:
    return Odmowa(
        kod="strona.rejestr_nieczytelny",
        komunikat=f"Nie udało się odczytać rejestru firm {rejestr}: {powod}.",
        co_dalej=f"Popraw albo usuń plik {rejestr}. Pusta lista firm nie zastąpi go.",
    )


def _pole(wpis: Mapping[str, object], pole: str, rejestr: Path) -> str:
    wartosc = wpis.get(pole)
    if not isinstance(wartosc, str) or not wartosc:
        raise _nieczytelny(rejestr, f"wpis nie ma tekstowego pola {pole}")
    return wartosc


def wczytaj_rejestr(rejestr: Path) -> tuple[WpisFirmy, ...]:
    """Wpisy rejestru. Brak pliku to pusty rejestr, uszkodzony plik to odmowa."""
    if not rejestr.is_file():
        return ()
    try:
        with rejestr.open("rb") as plik:
            dane: Mapping[str, object] = tomllib.load(plik)
    except (tomllib.TOMLDecodeError, OSError) as blad:
        raise _nieczytelny(rejestr, str(blad)) from blad
    surowe = dane.get("podmiot", [])
    if not isinstance(surowe, list):
        raise _nieczytelny(rejestr, "[[podmiot]] nie jest tablicą")
    wpisy: list[WpisFirmy] = []
    for pozycja in surowe:
        if not isinstance(pozycja, Mapping):
            raise _nieczytelny(rejestr, "wpis [[podmiot]] nie jest tabelą")
        wpisy.append(
            WpisFirmy(
                id=_pole(pozycja, "entity_id", rejestr),
                nazwa=_pole(pozycja, "nazwa", rejestr),
                config=Path(_pole(pozycja, "config", rejestr)),
            )
        )
    ids = [w.id for w in wpisy]
    if len(set(ids)) != len(ids):
        raise _nieczytelny(rejestr, "ten sam NIP występuje w kilku wpisach")
    return tuple(wpisy)


def _tekst_toml(wartosc: str) -> str:
    # Ukośnik i cudzysłów trzeba uciec, bo ścieżki Windows są pełne ukośników.
    # Tabulator TOML przyjmuje bez ucieczki, więc odmowa idzie tylko za znaki, których TOML nie przyjmuje.
    # Inaczej config przyjmowałby nazwę, której rejestr nie zapisze, i firma zostawałaby założona poza rejestrem.
    if any((ord(znak) < 0x20 and znak != "\t") or ord(znak) == 0x7F for znak in wartosc):
        raise Odmowa(
            kod="strona.rejestr_zly_tekst",
            komunikat="Nazwa i ścieżka w rejestrze są jednowierszowe.",
            co_dalej="Usuń znaki sterujące z nazwy firmy.",
        )
    return '"' + wartosc.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _zapisz(rejestr: Path, wpisy: tuple[WpisFirmy, ...]) -> None:
    linie = [_NAGLOWEK_REJESTRU]
    for wpis in wpisy:
        linie.append(
            "\n[[podmiot]]\n"
            f"entity_id = {_tekst_toml(wpis.id)}\n"
            f"nazwa = {_tekst_toml(wpis.nazwa)}\n"
            f"config = {_tekst_toml(str(wpis.config))}\n"
        )
    rejestr.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = rejestr.with_name(rejestr.name + ".tmp")
    tymczasowy.write_bytes("".join(linie).encode("utf-8"))
    # Zamiana nazwy zamiast dopisywania: przerwany zapis nie zgubi firm z rejestru.
    os.replace(tymczasowy, rejestr)
