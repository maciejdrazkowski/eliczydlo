"""Wybór programu przy starcie z wiersza poleceń.

Stan firmy rozstrzyga, którym programem prowadzi się jej księgi. Stary i nowy program
nie importują się nawzajem, więc każdy z nich jest importowany dopiero po wyborze.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
from pathlib import Path

from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy

NAZWA_CONFIGU = "config.toml"
# Ta sama nazwa co w `core.config`. Stałej stamtąd nie biorę, bo ten moduł nie importuje starego kodu.
ZMIENNA_SRODOWISKOWA_CONFIG = "ELICZYDLO_CONFIG"
KOD_ZAGUBIONA = "przeniesienie.zagubiona"
KOD_ODMOWA = 1
# Sprawdzenie pliku kopii nie otwiera bazy firmy, więc działa także przy firmie zagubionej.
_CO_DALEJ_SPRAWDZ_KOPIE = "Sprawdź plik kopii poleceniem: eliczydlo rdzen kopia-sprawdz-plik --sciezka PLIK."
# Moduły, których stary program nie zna. Przy firmie STARA dają wskazówkę zamiast pomocy argparse starego programu,
# a przy BRAK idą do nowego programu, który sam odpowiada.
_NOWE_TYLKO_MODUL = frozenset({"pcc", "rdzen"})
_OPIS_ZAGUBIONEJ = "Firma przeszła do nowych ksiąg, a plik tych ksiąg zniknął. Stary program nie otworzy starego pliku."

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
    # Konta strony czytają sekcję [strona] configu serwera, więc stan firmy ich nie dotyczy.
    if argv[:1] == ["strona"]:
        return _strona_konta(argv[1:])
    if _zawsze_nowe(_polecenie(argv)):
        _uzupelnij_znacznik_przy_poleceniu(argv)
        return _nowy(argv)
    config = znajdz_config(argv)
    modul = _polecenie(argv)[:1]
    nowy_tylko = bool(modul) and modul[0] in _NOWE_TYLKO_MODUL
    # Bez pliku configu nie ma firmy do wyboru. Moduły nowe stary program nie zna, więc idą do nowego.
    if config is None or not config.is_file():
        return _nowy(argv) if nowy_tylko else _stary(argv)
    try:
        stara = sciezka_starej(config)
        # stan_firmy sam zamienia zły znacznik na ZAGUBIONA, więc ValueError tutaj pochodzi tylko z configu.
        stan = stan_firmy(stara)
    except ValueError:
        return _odmow_konfiguracji(config)
    except OSError as blad:
        return _odmow_odczytu(blad)
    if stan is StanFirmy.NOWA:
        _uzupelnij_znacznik(stara)
        _kopia_dzienna_przy_starcie(config)
        return _nowy(argv)
    if stan is StanFirmy.ZAGUBIONA:
        return _odmow_zagubiona(config)
    if nowy_tylko:
        if stan is StanFirmy.STARA:
            return _odmow_nowego_modulu(config, modul[0])
        # BRAK: firmy jeszcze nie ma w starym programie, a stary nie zna tego modułu, więc odpowiada nowy.
        return _nowy(argv)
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


def _config_polecenia(argv: list[str]) -> Path | None:
    # Zlecenie ksiąg niesie config firmy w pliku, a nie w argumentach. Szukanie w górę trafiłoby w cudzy config.
    if argv[:1] == ["zlecenie-ksiag"]:
        from eliczydlo.przeniesienie.zlecenie import config_ze_zlecenia

        return config_ze_zlecenia(argv[1:])
    return znajdz_config(argv)


def _uzupelnij_znacznik_przy_poleceniu(argv: list[str]) -> None:
    # Polecenie zawsze nowe nie czyta stanu, ale gdy config wskazuje firmę w nowych księgach, jej znacznik trzeba uzupełnić.
    config = _config_polecenia(argv)
    if config is None or not config.is_file():
        return
    # Zepsuty albo nieczytelny config nie może zatrzymać polecenia, które wcześniej go nie czytało.
    try:
        stara = sciezka_starej(config)
        stan = stan_firmy(stara)
    except (OSError, ValueError) as blad:
        _ostrzez_znacznik(blad)
        return
    if stan is StanFirmy.NOWA:
        _uzupelnij_znacznik(stara)


def _uzupelnij_znacznik(stara: Path) -> None:
    # Błąd zapisu to ostrzeżenie: firma dalej pracuje. Bez znacznika zniknięcie nowego pliku dałoby stan STARA albo
    # BRAK zamiast ZAGUBIONA, czyli stary program otworzyłby stare księgi. Przy następnym starcie próba powtórzy się sama.
    # Import w funkcji, bo blokada należy do nowego programu, a ten moduł importuje program dopiero po wyborze.
    from eliczydlo.przeniesienie.blokada import uzupelnij_znacznik
    from eliczydlo.silnik.odmowa import Odmowa

    try:
        uzupelnij_znacznik(stara)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        _ostrzez_znacznik(blad)


def _ostrzez_znacznik(blad: Exception) -> None:
    print(
        f"Znacznik firmy nie został uzupełniony: {str(blad).rstrip('.')}. "
        "Polecenie wykonuje się dalej, a uzupełnienie powtórzy się przy następnym starcie.",
        file=sys.stderr,
    )


def _nowy(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby nowy program nie ciągnął starego kodu.
    if argv[:1] == ["zlecenie-ksiag"]:
        from eliczydlo.przeniesienie.zlecenie import main as main_zlecenia

        return main_zlecenia(argv[1:])
    from eliczydlo.operacje.cli import main as main_nowego

    return main_nowego(argv)


def _strona_lokalna(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby strona nie ciągnęła się przy innych poleceniach.
    from eliczydlo.strona.lokalna import main as main_strony

    return main_strony(argv)


def _strona_konta(argv: list[str]) -> int:
    # Import dopiero po wyborze. Moduł nie importuje `eliczydlo.web`, bo to stary kod.
    from eliczydlo.strona.logowanie.polecenia import main as main_kont

    return main_kont(argv)


def _stary(argv: list[str]) -> int:
    # Import dopiero po wyborze, żeby stary program nie ciągnął nowego kodu.
    from eliczydlo.__main__ import main as main_stary

    return main_stary(argv)


def _kopia_dzienna_przy_starcie(config: Path) -> None:
    # Kopia raz dziennie idzie tą samą operacją co `rdzen kopia-zrob`, więc ma wpis w `kopia_zapasowa`
    # i dzisiejsza kopia jest ta sama dla wysyłki. Start ma być cichy, więc wynik operacji przechwytujemy.
    # Błąd to ostrzeżenie: firma dalej działa, a kopia powstanie przy następnym starcie. Komunikat niesie
    # przyczynę z odmowy operacji i katalog kopii, bo bez nich nie wiadomo, czego poprawić.
    wynik = io.StringIO()
    with contextlib.redirect_stdout(wynik):
        kod = _nowy(["rdzen", "kopia-zrob", "--config", str(config), "--raz-dziennie", "TAK", "--json"])
    if kod != 0:
        print(
            f"Kopia nowych ksiąg się nie udała: {_powod_kopii(wynik.getvalue())}. "
            f"Katalog kopii: {_katalog_kopii_tekst(config)}. "
            "Polecenie wykonuje się dalej, a kopia powstanie przy następnym starcie.",
            file=sys.stderr,
        )


def _powod_kopii(wyjscie: str) -> str:
    # Wynik `--json` ma odmowę z komunikatem dla człowieka; bez niej zostaje ogólne zdanie.
    try:
        odpowiedz = json.loads(wyjscie)
    except json.JSONDecodeError:
        return "operacja nie zwróciła wyniku"
    odmowy = odpowiedz.get("odmowa") or []
    if not odmowy:
        return "operacja nie zwróciła odmowy"
    return str(odmowy[0]["komunikat"]).rstrip(".")


def _katalog_kopii_tekst(config: Path) -> str:
    # Zła wartość w configu nie zmienia tego, że kopia się nie udała, więc zamiast katalogu pokazujemy odmowę.
    from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
    from eliczydlo.silnik.odmowa import Odmowa

    try:
        return str(katalog_kopii_firmy(config))
    except Odmowa as blad:
        return blad.komunikat.rstrip(".")


def _odmow_konfiguracji(config: Path) -> int:
    print(f"Nie da się odczytać bazy firmy z configu {config}.")
    print('W config.toml sprawdź składnię i sekcję [sciezki] z baza_danych, np. baza_danych = "eliczydlo.db".')
    return KOD_ODMOWA


def _odmow_nowego_modulu(config: Path, modul: str) -> int:
    print(f"Firma jest jeszcze w starym programie, a polecenie „{modul}” działa tylko w nowych księgach.")
    # Każde polecenie w osobnym wierszu, bez końcowej kropki, żeby dało się je skopiować wprost.
    print("Przeniesienie w trzech krokach:")
    print(f'1. Sprawdź gotowość: eliczydlo przeniesienie sprawdz --config "{config}"')
    print("   SKROT w kroku 2 zamień na skrót z wyniku sprawdzenia, kolumna „Skrót raportu”.")
    print(f'2. Zatwierdź raport: eliczydlo przeniesienie zatwierdz --config "{config}" --skrot SKROT')
    print(f'3. Przełącz firmę: eliczydlo przeniesienie wykonaj --config "{config}"')
    return KOD_ODMOWA


def _odmow_odczytu(blad: OSError) -> int:
    # Zepsuty dostęp do configu albo bazy to odmowa z przyczyną, a nie traceback.
    print(f"Nie da się odczytać plików firmy: {blad}.")
    print("Sprawdź prawo odczytu tych plików i uruchom polecenie ponownie.")
    return KOD_ODMOWA


def _odmow_zagubiona(config: Path) -> int:
    # Import w funkcji, bo ten plik importuje program dopiero po wyborze.
    from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy, kopie
    from eliczydlo.silnik.odmowa import Odmowa

    try:
        katalog = katalog_kopii_firmy(config)
    except Odmowa as blad:
        # Bez katalogu kopii nie wskażemy pliku, ale odmowa o katalogu idzie razem z resztą komunikatu.
        print(_OPIS_ZAGUBIONEJ)
        print(blad.komunikat)
        print(f"{blad.co_dalej} {_CO_DALEJ_SPRAWDZ_KOPIE} Kopię nowych ksiąg odtworzysz albo zwrócisz plik na miejsce, gdy katalog będzie wskazany.")
        print(f"Kod: {KOD_ZAGUBIONA}")
        return KOD_ODMOWA
    odmowa = Odmowa(
        kod=KOD_ZAGUBIONA,
        komunikat=_OPIS_ZAGUBIONEJ,
        co_dalej=(
            f"{_CO_DALEJ_SPRAWDZ_KOPIE} Potem odtwórz kopię nowych ksiąg z katalogu {katalog} albo zwróć plik na miejsce."
        ),
    )
    print(odmowa.komunikat)
    print(odmowa.co_dalej)
    print(f"Kod: {odmowa.kod}")
    # Tylko kopie nowych ksiąg. Stare zrzuty starego programu mogą leżeć w tym samym katalogu.
    nazwy = [kopia.nazwa for kopia in kopie(katalog)]
    if nazwy:
        print(f"Kopie w {katalog}:")
        for nazwa in nazwy:
            print(f"  {nazwa}")
    else:
        print(f"Brak kopii w {katalog}.")
    return KOD_ODMOWA


def wyjscie_utf8() -> None:
    # Na Windows potok ma kodowanie cp1252, które nie zna polskich liter. Strumień bywa None pod pythonw,
    # a wtedy `print` nic nie robi i nie ma czego przestawiać.
    for strumien in (sys.stdout, sys.stderr):
        if isinstance(strumien, io.TextIOWrapper):
            strumien.reconfigure(encoding="utf-8")


if __name__ == "__main__":
    wyjscie_utf8()
    sys.exit(main(sys.argv[1:]))
