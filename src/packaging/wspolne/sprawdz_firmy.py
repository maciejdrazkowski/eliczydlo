"""Odmowa instalatora, gdy któraś firma nadal prowadzi się w starym programie.

Plik tylko czyta rejestr, configi, `okno.toml` i stan firmy (`eliczydlo.stan_firmy`). Nie otwiera baz
i niczego nie zapisuje, bo odmowa ma zostawić program bez zmian. Wołają go: exe `sprawdz-firmy` w instalatorze
Windows (przed czymkolwiek), `src/packaging/linux/instaluj.sh` i `deploy/instaluj.sh` (przed przełączeniem
`biezace` i przed zatrzymaniem usług). Import `eliczydlo` wymaga `src` na ścieżce: `PYTHONPATH` albo `--paths`.

Kody wyjścia:
  0 żadna firma nie ma samego starego pliku, instalator działa dalej,
  3 są firmy, które nadal potrzebują starego programu; raport wymienia je z nazwą,
  4 rejestr, config albo `okno.toml` nie daje się odczytać, config nie istnieje albo firma jest ZAGUBIONA.
"""

from __future__ import annotations

import argparse
import os
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy

KOD_OK = 0
KOD_STARA = 3
KOD_NIEODCZYTANE = 4
# Ta sama nazwa co `core.config.ZMIENNA_SRODOWISKOWA_CONFIG`; program i instalatory czytają configu z niej.
ZMIENNA_CONFIG = "ELICZYDLO_CONFIG"
# Ostatnie wydanie, w którym firma przechodzi do nowego programu. Prowadzący ustawia je przy wydaniu końcowym.
OSTATNIE_WYDANIE_PRZEJSCIOWE = "0.2.1"
TRYB_SERWER = "serwer"
_TRYBY_OKNA = ("lokalny", TRYB_SERWER)
# Raport dla instalatora Windows w kodowaniu ANSI, bo Inno Setup czyta go przez `LoadStringFromFile` bez BOM.
KODOWANIE_RAPORTU = "cp1250"


@dataclass(frozen=True, slots=True)
class StaraFirma:
    id: str
    nazwa: str
    config: Path
    powod: str


class BladSprawdzenia(Exception):
    """Plik nie daje się odczytać, więc o firmach nie wolno zgadywać. Kod wyjścia 4."""

    def __init__(self, plik: Path, powod: str) -> None:
        super().__init__(f"{plik}: {powod}")
        self.plik = plik
        self.powod = powod


@dataclass(frozen=True, slots=True)
class _Firma:
    id: str
    nazwa: str
    config: Path


def sprawdz(rejestr: Path, config: Path | None, okno: Path) -> tuple[StaraFirma, ...]:
    """Firmy, którym potrzebny jest stary program. Pusta krotka znaczy, że instalator może działać dalej.

    Sprawdza wpisy rejestru oraz config ze zmiennej `ELICZYDLO_CONFIG` (`config`), jeśli nie ma go w rejestrze.
    Rzuca `BladSprawdzenia`, gdy któryś plik nie daje się odczytać.
    """
    tryb = _tryb_okna(okno)
    firmy = list(_firmy_z_rejestru(rejestr))
    if config is not None and all(firma.config != config for firma in firmy):
        firmy.append(_firma_z_configu(config))
    stare: list[StaraFirma] = []
    for firma in firmy:
        stara = _ocen(firma, tryb)
        if stara is not None:
            stare.append(stara)
    return tuple(stare)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="sprawdz-firmy", allow_abbrev=False)
    parser.add_argument("--rejestr", type=Path, required=True, metavar="PLIK")
    parser.add_argument("--okno", type=Path, required=True, metavar="PLIK")
    parser.add_argument(
        "--raport",
        type=Path,
        metavar="PLIK",
        help="zapisz komunikat do pliku zamiast na standardowe wyjście (instalator Windows)",
    )
    wynik = parser.parse_args(list(argv))
    zmienna = os.environ.get(ZMIENNA_CONFIG, "")
    config = Path(zmienna) if zmienna else None
    try:
        stare = sprawdz(wynik.rejestr, config, wynik.okno)
    except BladSprawdzenia as blad:
        _napisz(_komunikat_nieodczytane(blad), wynik.raport)
        return KOD_NIEODCZYTANE
    if not stare:
        return KOD_OK
    _napisz(_komunikat_stare(stare), wynik.raport)
    return KOD_STARA


def _tryb_okna(okno: Path) -> str:
    """Tryb z `okno.toml`. Brak pliku to tryb lokalny, tak jak w wyborze programu."""
    if not okno.is_file():
        return "lokalny"
    sekcja = _czytaj_toml(okno).get("okno", {})
    if not isinstance(sekcja, dict):
        raise BladSprawdzenia(okno, "sekcja [okno] nie jest tabelą")
    tryb = sekcja.get("tryb", "lokalny")
    if tryb not in _TRYBY_OKNA:
        raise BladSprawdzenia(okno, f"nieznany tryb {tryb!r}, dozwolone: lokalny albo serwer")
    return str(tryb)


def _firmy_z_rejestru(rejestr: Path) -> tuple[_Firma, ...]:
    """Wpisy `[[podmiot]]`. Brak pliku to pusty rejestr, uszkodzony plik to odmowa."""
    if not rejestr.is_file():
        return ()
    surowe = _czytaj_toml(rejestr).get("podmiot", [])
    if not isinstance(surowe, list):
        raise BladSprawdzenia(rejestr, "[[podmiot]] nie jest tablicą")
    firmy: list[_Firma] = []
    for pozycja in surowe:
        if not isinstance(pozycja, dict):
            raise BladSprawdzenia(rejestr, "wpis [[podmiot]] nie jest tabelą")
        firmy.append(
            _Firma(
                id=_tekst(pozycja, "entity_id", rejestr),
                nazwa=_tekst(pozycja, "nazwa", rejestr),
                config=Path(_tekst(pozycja, "config", rejestr)),
            )
        )
    if len({firma.id for firma in firmy}) != len(firmy):
        raise BladSprawdzenia(rejestr, "ten sam NIP występuje w kilku wpisach")
    return tuple(firmy)


def _firma_z_configu(config: Path) -> _Firma:
    """Firma z configu spoza rejestru. Brak pliku zgłosi `_ocen`, więc tu wystarczy zebrać dane, jeśli są."""
    if not config.is_file():
        return _Firma(id="", nazwa=str(config), config=config)
    firma = _czytaj_toml(config).get("firma")
    if not isinstance(firma, dict):
        return _Firma(id="", nazwa=str(config), config=config)
    nazwa = str(firma.get("nazwa", "")) or str(config)
    return _Firma(id=str(firma.get("nip", "")), nazwa=nazwa, config=config)


def _ocen(firma: _Firma, tryb_okna: str) -> StaraFirma | None:
    """Czy firma potrzebuje starego programu. Stan ZAGUBIONA to odmowa, a nie decyzja o starym pliku."""
    if not firma.config.is_file():
        raise BladSprawdzenia(firma.config, "nie ma pliku configu")
    dane = _czytaj_toml(firma.config)
    try:
        stara = sciezka_starej(firma.config)
        stan = stan_firmy(stara)
    except (OSError, ValueError) as blad:
        raise BladSprawdzenia(firma.config, f"nie da się ustalić bazy firmy ({blad})") from blad
    if stan is StanFirmy.ZAGUBIONA:
        raise BladSprawdzenia(stara, "firma ZAGUBIONA: po przełączeniu nie ma pliku nowych ksiąg, a starego nie wolno przywracać")
    # Config z [zdalny] działa przez stary program, chyba że okno.toml ustawia tryb serwera (tak samo jak wybór programu).
    if "zdalny" in dane:
        if tryb_okna == TRYB_SERWER:
            return None
        return StaraFirma(firma.id, firma.nazwa, firma.config, "config ma [zdalny], a okno.toml nie ma trybu serwer")
    if stan is StanFirmy.STARA:
        return StaraFirma(firma.id, firma.nazwa, firma.config, "prowadzona w starym programie, jest stary plik bazy")
    return None


def _czytaj_toml(plik: Path) -> dict[str, object]:
    try:
        with plik.open("rb") as wejscie:
            dane: dict[str, object] = tomllib.load(wejscie)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as blad:
        raise BladSprawdzenia(plik, f"nie da się odczytać ({blad})") from blad
    return dane


def _tekst(pozycja: dict[str, object], pole: str, plik: Path) -> str:
    wartosc = pozycja.get(pole)
    if not isinstance(wartosc, str) or not wartosc:
        raise BladSprawdzenia(plik, f"wpis nie ma tekstowego pola {pole}")
    return wartosc


def _komunikat_stare(stare: tuple[StaraFirma, ...]) -> str:
    linie = ["Instalacja odmówiona: te firmy nadal prowadzą się w starym programie:"]
    for firma in stare:
        etykieta = f"{firma.nazwa} (NIP {firma.id})" if firma.id else firma.nazwa
        linie.append(f"  {etykieta}: {firma.powod}.")
    linie.append(
        f"Przenieś je do nowego programu w wydaniu przejściowym {OSTATNIE_WYDANIE_PRZEJSCIOWE} "
        "(ekran „Nowe księgi”), potem uruchom instalator jeszcze raz."
    )
    linie.append("Nic nie zostało zmienione.")
    return "\n".join(linie)


def _komunikat_nieodczytane(blad: BladSprawdzenia) -> str:
    return (
        f"Nie da się sprawdzić firm: {blad.plik}: {blad.powod}.\n"
        "Popraw ten plik albo wskaż właściwy, potem uruchom instalator ponownie. Nic nie zostało zmienione."
    )


def _napisz(tekst: str, raport: Path | None) -> None:
    if raport is None:
        print(tekst)
        return
    raport.write_bytes((tekst + "\n").encode(KODOWANIE_RAPORTU, errors="replace"))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
