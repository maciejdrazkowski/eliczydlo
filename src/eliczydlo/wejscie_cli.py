"""Wybór programu przy starcie z wiersza poleceń.

Stan firmy rozstrzyga, którym programem prowadzi się jej księgi. Stary i nowy program
nie importują się nawzajem, więc każdy z nich jest importowany dopiero po wyborze.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy

NAZWA_CONFIGU = "config.toml"
# Ta sama nazwa co w `core.config`. Stałej stamtąd nie biorę, bo ten moduł nie importuje starego kodu.
ZMIENNA_SRODOWISKOWA_CONFIG = "ELICZYDLO_CONFIG"
KATALOG_KOPII = "kopie-ksiag"
KOD_ZAGUBIONA = "przeniesienie.zagubiona"
KOD_ODMOWA = 1

# Polecenia nowego programu działają bez względu na stan firmy, bo nie otwierają jej starych ksiąg.
# `zlecenie-ksiag` to polecenie, nie moduł: ramka okna wysyła je do nowego programu także przy firmie STARA.
_ZAWSZE_NOWE_MODUL = frozenset({"okno", "zadania", "operacje", "przeniesienie", "zlecenie-ksiag"})
# Pary (moduł, polecenie) nowego programu. Operacje zakresu PROGRAM działają bez configu firmy, więc
# ich pary nie mogą zależeć od tego, czy config istnieje.
_ZAWSZE_NOWE_PARY = frozenset(
    {("rdzen", "kopia-sprawdz-plik"), ("rdzen", "firma-zaloz"), ("rdzen", "baza-aktualizuj")}
)


def main(argv: list[str]) -> int:
    # Strona lokalna ma podpolecenie na początku, a jej opcje idą za nim. Wybiera ją ramka okna.
    if argv[:1] == ["strona-lokalna"]:
        return _strona_lokalna(argv[1:])
    if _zawsze_nowe(_polecenie(argv)):
        return _nowy(argv)
    config = znajdz_config(argv)
    # Bez pliku configu nie ma firmy do wyboru, więc działa stary program.
    if config is None or not config.is_file():
        return _stary(argv)
    stara = sciezka_starej(config)
    stan = stan_firmy(stara)
    if stan is StanFirmy.NOWA:
        _kopia_dzienna_przy_starcie(stara)
        return _nowy(argv)
    if stan is StanFirmy.ZAGUBIONA:
        return _odmow_zagubiona(stara)
    # BRAK i STARA: stary program prowadzi firmę po staremu.
    return _stary(argv)


def znajdz_config(argv: list[str]) -> Path | None:
    """Plik `config.toml` w kolejności: `--config`, zmienna `ELICZYDLO_CONFIG`, szukanie w górę od pakietu.

    Jawna ścieżka wraca także wtedy, gdy pliku nie ma. Wtedy wybór kieruje do starego programu,
    który zgłasza ten błąd tak jak dotąd. Szukanie w górę zwraca tylko istniejący plik.
    """
    jawny = _wartosc_config(argv)
    if jawny is not None:
        return Path(jawny)
    if ZMIENNA_SRODOWISKOWA_CONFIG in os.environ:
        return Path(os.environ[ZMIENNA_SRODOWISKOWA_CONFIG])
    return _szukaj_w_gore(Path(__file__).resolve())


def _szukaj_w_gore(start: Path) -> Path | None:
    for kandydat in (start, *start.parents):
        plik = kandydat / NAZWA_CONFIGU
        if plik.is_file():
            return plik
    return None


def _wartosc_config(argv: list[str]) -> str | None:
    """Ostatnia wartość `--config PLIK` albo `--config=PLIK`, bo tak działa argparse."""
    wartosc: str | None = None
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--config":
            if i + 1 < len(argv):
                wartosc = argv[i + 1]
            i += 2
            continue
        if token.startswith("--config="):
            wartosc = token.removeprefix("--config=")
        i += 1
    return wartosc


def _polecenie(argv: list[str]) -> tuple[str, ...]:
    """Pierwsze dwa argumenty pozycyjne, pominąwszy `--config` razem z wartością.

    Stary program ma polecenie na początku, nowy moduł i polecenie. Wartość opcji
    nie jest tu pozycyjna, więc `--config PLIK` nie może przesunąć wyboru.
    """
    pozycyjne: list[str] = []
    i = 0
    while i < len(argv) and len(pozycyjne) < 2:
        token = argv[i]
        if token == "--config":
            i += 2
            continue
        if not token.startswith("-"):
            pozycyjne.append(token)
        i += 1
    return tuple(pozycyjne)


def _zawsze_nowe(polecenie: tuple[str, ...]) -> bool:
    if not polecenie:
        return False
    if polecenie[0] in _ZAWSZE_NOWE_MODUL:
        return True
    return polecenie in _ZAWSZE_NOWE_PARY


def _nowy(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby nowy program nie ciągnął starego kodu.
    from eliczydlo.operacje.cli import main as main_nowego

    return main_nowego(argv)


def _strona_lokalna(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby strona nie ciągnęła się przy innych poleceniach.
    from eliczydlo.strona.lokalna import main as main_strony

    return main_strony(argv)


def _stary(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby stary program nie ciągnął nowego kodu.
    from eliczydlo.__main__ import main as main_stary

    return main_stary(argv)


def _kopia_dzienna_przy_starcie(stara: Path) -> None:
    # Kopia raz dziennie. Błąd to ostrzeżenie: firma dalej działa, a kopia powstanie przy następnym starcie.
    # Import w funkcji, bo ten plik importuje nowy kod dopiero po wyborze programu.
    import sqlite3

    from eliczydlo.silnik.baza.kopia import kopia_dzienna
    from eliczydlo.silnik.odmowa import Odmowa
    from eliczydlo.silnik.zegar import Zegar
    from eliczydlo.stan_firmy import sciezka_nowej

    try:
        kopia_dzienna(sciezka_nowej(stara), stara.parent / KATALOG_KOPII, Zegar())
    except (OSError, sqlite3.Error, Odmowa) as blad:
        print(
            f"Kopia nowych ksiąg się nie udała: {blad}. Kopia powstanie przy następnym starcie.",
            file=sys.stderr,
        )


def _odmow_zagubiona(stara: Path) -> int:
    # Import w funkcji, bo ten plik importuje program dopiero po wyborze.
    from eliczydlo.silnik.odmowa import Odmowa

    odmowa = Odmowa(
        kod=KOD_ZAGUBIONA,
        komunikat=(
            "Firma przeszła do nowych ksiąg, a plik tych ksiąg zniknął. "
            "Stary program nie otworzy starego pliku."
        ),
        co_dalej="Odtwórz kopię nowych ksiąg z katalogu kopie-ksiag albo zwróć plik na miejsce.",
    )
    print(odmowa.komunikat)
    print(odmowa.co_dalej)
    katalog = stara.parent / KATALOG_KOPII
    kopie = sorted(plik.name for plik in katalog.iterdir()) if katalog.is_dir() else []
    if kopie:
        print(f"Kopie w {katalog}:")
        for nazwa in kopie:
            print(f"  {nazwa}")
    else:
        print(f"Brak kopii w {katalog}.")
    return KOD_ODMOWA


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
