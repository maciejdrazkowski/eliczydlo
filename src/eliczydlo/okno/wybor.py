"""Wybór programu przy starcie okna: dotychczasowy albo nowy, i config firmy otwieranej na początku.

Wybór działa przed stroną i ramką, więc przed wyborem importuje tylko bibliotekę standardową,
`eliczydlo.stan_firmy` i `eliczydlo.okno.ramka`, które czytają oba programy. Warunki sprawdza się od góry,
pierwszy pasujący wiersz wygrywa, bo wcześniejszy warunek (np. tryb serwera) przebija późniejszy
(np. zdalny config). Pętla `main` uruchamia wybrany program i reaguje na kod wyjścia strony.
Kod programu importuje się dopiero po wyborze, a pobranie kopii w `_kopia_przy_starcie` robi to samo.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.okno import ramka
from eliczydlo.stan_firmy import StanFirmy, sciezka_starej, stan_firmy

if TYPE_CHECKING:
    from eliczydlo.strona.kopia import UstawieniaKopii

NAZWA_REJESTRU = "podmioty.toml"
NAZWA_PLIKU_OKNA = "okno.toml"
NAZWA_WYNIKU_KSIEG = "wynik-ksiag.json"
NAZWA_ZLECENIA_KSIEG = "zlecenie-ksiag.json"
NAZWA_DALEJ = "dalej.json"
NAZWA_LOGU_STRONY = "strona.log"
ZMIENNA_CONFIG = "ELICZYDLO_CONFIG"
TRYB_SERWER = "serwer"
# Kody wyjścia strony lokalnej, które obsługuje pętla `main`.
KOD_ZLECENIA = 20
KOD_USTAWIEN = 21
KOD_DALEJ = 22
LINII_LOGU = 20
NAZWA_DOTYCHCZASOWEGO = "eliczydlo-okno-dotychczasowe.exe"
PYTHON_SYSTEMOWY = "/usr/bin/python3"
POLECENIE_INSTALACJI = "bash src/packaging/linux/instaluj.sh"
_TRYBY_OKNA = ("lokalny", TRYB_SERWER)
_WIDOKI_OKNA = ("okno", "przegladarka")
_RAMKA = Path(__file__).resolve().parent / "ramka.py"


class Program(Enum):
    STARY = "stary"
    NOWY = "nowy"


@dataclass(frozen=True, slots=True)
class WyborProgramu:
    program: Program
    config: Path | None
    nowe_ksiegi: bool


@dataclass(frozen=True, slots=True)
class _WpisRejestru:
    nip: str
    config: Path


def wybierz(argv: tuple[str, ...], srodowisko: Mapping[str, str], stan: Path) -> WyborProgramu:
    """Program i config dla tego startu: pierwszy pasujący wiersz tabeli z kontraktu wygrywa.

    Wskazany config, którego nie ma, nie wraca do rejestru i nie jest odmową, bo start idzie jak pierwsze uruchomienie.
    Nieczytelny rejestr, okno.toml albo config to `ValueError`, nie cicha decyzja.
    """
    wynik = _parser().parse_args(argv)
    katalog = _katalog_danych(srodowisko)
    tryb, ostatnia = _czytaj_okno(katalog / NAZWA_PLIKU_OKNA)
    wpisy = _wpisy_rejestru(katalog / NAZWA_REJESTRU)
    config = _config_do_otwarcia(_wskazany_config(wynik.config, srodowisko), ostatnia, wpisy)

    if wynik.nowe_ksiegi or (stan / NAZWA_WYNIKU_KSIEG).exists() or (stan / NAZWA_ZLECENIA_KSIEG).exists():
        return WyborProgramu(Program.NOWY, config, nowe_ksiegi=True)
    if tryb == TRYB_SERWER:
        return WyborProgramu(Program.NOWY, config, nowe_ksiegi=False)
    if config is None:
        return WyborProgramu(Program.NOWY, None, nowe_ksiegi=False)
    if _ma_sekcje_zdalny(config) or stan_firmy(sciezka_starej(config)) is StanFirmy.STARA:
        return WyborProgramu(Program.STARY, config, nowe_ksiegi=False)
    # Nowa, zagubiona albo bez bazy: nowa strona sama pokaże, co z tą firmą zrobić.
    return WyborProgramu(Program.NOWY, config, nowe_ksiegi=False)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eliczydlo-okno", allow_abbrev=False)
    parser.add_argument("--config", type=Path, metavar="PLIK")
    # Tryb przeglądarki i jego kolejność czyta ramka, tutaj wystarczy go przyjąć.
    parser.add_argument("--przegladarka", action="store_true")
    parser.add_argument("--nowe-ksiegi", action="store_true")
    return parser


def _wskazany_config(argument: Path | None, srodowisko: Mapping[str, str]) -> Path | None:
    # Jawny `--config` przebija zmienną, bo to użytkownik podał go w tej chwili.
    if argument is not None:
        return argument
    wartosc = srodowisko.get(ZMIENNA_CONFIG, "")
    return Path(wartosc) if wartosc else None


def _config_do_otwarcia(wskazany: Path | None, ostatnia: str, wpisy: tuple[_WpisRejestru, ...]) -> Path | None:
    """Config, który wolno otworzyć, albo `None`. Wskazany config nie wraca do rejestru, gdy go brakuje."""
    if wskazany is not None:
        return _istniejacy(wskazany)
    if ostatnia:
        # Zniknięta ostatnia firma nie oddaje pierwszej z rejestru: strona pokaże listę firm.
        return _istniejacy(next((w.config for w in wpisy if w.nip == ostatnia), None))
    return _istniejacy(wpisy[0].config if wpisy else None)


def _istniejacy(config: Path | None) -> Path | None:
    return config if config is not None and config.is_file() else None


def _katalog_danych(srodowisko: Mapping[str, str]) -> Path:
    # Ten sam wybór co przy spisie podmiotów: %APPDATA% na Windows, poza tym katalog domowy.
    appdata = srodowisko.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "eliczydlo"
    domowy = srodowisko.get("HOME", "")
    return (Path(domowy) if domowy else Path.home()) / ".eliczydlo"


def _czytaj_okno(plik: Path) -> tuple[str, str]:
    """Tryb i NIP ostatniej firmy z `okno.toml`. Brak pliku to tryb lokalny bez ostatniej firmy."""
    if not plik.is_file():
        return "lokalny", ""
    okno = _czytaj_toml(plik).get("okno", {})
    if not isinstance(okno, dict):
        raise ValueError(f"W {plik} sekcja [okno] nie jest tabelą.")
    tryb = okno.get("tryb", "lokalny")
    ostatnia = okno.get("ostatnia", "")
    widok = okno.get("widok", "okno")
    if not isinstance(tryb, str) or not isinstance(ostatnia, str) or not isinstance(widok, str):
        raise ValueError(f"W {plik} pola [okno] tryb, widok i ostatnia muszą być tekstem.")
    # Literówka nie może po cichu wybrać innego programu, więc nieznana wartość jest błędem z komunikatem.
    if tryb not in _TRYBY_OKNA:
        raise ValueError(f"W {plik} nieznany tryb {tryb!r}. Dozwolone: lokalny albo serwer. Popraw go w okno.toml.")
    if widok not in _WIDOKI_OKNA:
        raise ValueError(f"W {plik} nieznany widok {widok!r}. Dozwolone: okno albo przegladarka. Popraw go w okno.toml.")
    return tryb, ostatnia


def _wpisy_rejestru(plik: Path) -> tuple[_WpisRejestru, ...]:
    """Wpisy `[[podmiot]]` w kolejności pliku. Brak pliku to pusty rejestr."""
    if not plik.is_file():
        return ()
    surowe = _czytaj_toml(plik).get("podmiot", [])
    if not isinstance(surowe, list):
        raise ValueError(f"W {plik} [[podmiot]] nie jest tablicą.")
    wpisy: list[_WpisRejestru] = []
    for surowy in surowe:
        if not isinstance(surowy, dict):
            raise ValueError(f"W {plik} wpis [[podmiot]] nie jest tabelą.")
        nip = surowy.get("entity_id")
        config = surowy.get("config")
        if not isinstance(nip, str) or not isinstance(config, str):
            raise ValueError(f"W {plik} wpis [[podmiot]] nie ma tekstowych pól entity_id i config.")
        wpisy.append(_WpisRejestru(nip=nip, config=Path(config)))
    return tuple(wpisy)


def _ma_sekcje_zdalny(config: Path) -> bool:
    return "zdalny" in _czytaj_toml(config)


def _czytaj_toml(plik: Path) -> dict[str, object]:
    try:
        return tomllib.loads(plik.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as blad:
        raise ValueError(f"Nie da się odczytać pliku {plik}: {blad}") from blad


def katalog_stanu(srodowisko: Mapping[str, str], platforma: str) -> Path:
    """Katalog stanu okna. To ta sama ścieżka co w ramce, która ma własną kopię, bo działa bez pakietu."""
    if platforma == "win32":
        return Path(srodowisko["LOCALAPPDATA"]) / "eliczydlo-okno"
    domowy = srodowisko.get("HOME", "")
    baza = srodowisko.get("XDG_STATE_HOME") or str((Path(domowy) if domowy else Path.home()) / ".local" / "state")
    return Path(baza) / "eliczydlo"


class _Start(Enum):
    """Jak ruszyć po sprawdzeniu kopii: zwykła strona, strona kopii tylko do odczytu albo koniec."""

    ZWYKLY = "zwykly"
    KOPIA = "kopia"
    ZAKONCZ = "zakoncz"


def main(argv: list[str]) -> int:
    """Pętla startu: wybiera program, uruchamia go i reaguje na kod wyjścia strony.

    `--ramka` uruchamia samą ramkę. Na Windows ten sam plik exe niesie oba tryby, na Linuksie ramkę
    uruchamia interpreter okna z pliku `ramka.py`. Kody 20 i 21 wracają do wyboru: ramka już wykonała
    zlecenie, a ustawienia czyta się od nowa. Kod 22 uruchamia dotychczasowy program wg `dalej.json`.
    Każdy inny kod to błąd strony. Błędny plik albo okno.toml to komunikat, nie ślad stosu.
    """
    if argv[:1] == ["--ramka"]:
        return ramka.main(argv[1:])
    try:
        return _petla(tuple(argv))
    except ValueError as blad:
        _komunikat(ramka.NAZWA, str(blad))
        return 1
    except _AwariaOkna:
        return 1


def _petla(argumenty: tuple[str, ...]) -> int:
    stan = katalog_stanu(os.environ, sys.platform)
    while True:
        wybor = wybierz(argumenty, os.environ, stan)
        if _trzeba_wskazac_config(wybor, argumenty):
            wskazany = _wybierz_config()
            if wskazany is None:
                return 0
            # Wskazany config wchodzi jak `--config` z wiersza poleceń, więc wybór idzie od nowa tą samą drogą
            argumenty = ("--config", str(wskazany), *argumenty)
            continue
        if wybor.program is Program.STARY:
            return _uruchom_dotychczasowy(wybor.config)
        start = _kopia_przy_starcie(wybor, _katalog_danych(os.environ))
        if start is _Start.ZAKONCZ:
            return 1
        kod = _uruchom_ramke(wybor, argumenty, kopia=start is _Start.KOPIA)
        if kod in (KOD_ZLECENIA, KOD_USTAWIEN):
            continue
        if kod == KOD_DALEJ:
            return _uruchom_dotychczasowy(_cel_dalej(stan))
        if kod != 0:
            _pokaz_blad_strony(stan, kod)
        return kod


def _trzeba_wskazac_config(wybor: WyborProgramu, argumenty: tuple[str, ...]) -> bool:
    """Okno pyta o config tylko wtedy, gdy nie ma ani firmy w rejestrze, ani configu z wiersza poleceń lub zmiennej.

    Przy zniknięciu configu ostatniej firmy rejestr nie jest pusty, więc strona pokaże listę zamiast okna wyboru.
    W trybie serwera firmy nie wybiera się z komputera, a anulowanie okna zamknęłoby start kodem 0 przed stroną.
    Tryb kopii jest tylko odmianą trybu serwera, więc tu też wystarcza ten warunek.
    """
    if wybor.program is not Program.NOWY or wybor.config is not None or "--config" in argumenty:
        return False
    if os.environ.get(ZMIENNA_CONFIG) or _parser().parse_args(argumenty).przegladarka:
        return False
    if _polecenie_ramki() is None:
        return False
    katalog = _katalog_danych(os.environ)
    tryb, _ostatnia = _czytaj_okno(katalog / NAZWA_PLIKU_OKNA)
    if tryb == TRYB_SERWER:
        return False
    return not _wpisy_rejestru(katalog / NAZWA_REJESTRU)


def _uruchom_ramke(wybor: WyborProgramu, argumenty: tuple[str, ...], *, kopia: bool) -> int:
    # Ramka dostaje: opcje, PROGRAM bazowy (zlecenie ksiąg) i ARGUMENTY strony.
    polecenie = _polecenie_ramki()
    przegladarka = _parser().parse_args(argumenty).przegladarka or polecenie is None
    opcje = ("--przegladarka",) if przegladarka else ()
    if kopia:
        # Ramka bez tej opcji wzięłaby adres serwera z okno.toml, bo kopia ma tryb serwera.
        opcje = (*opcje, "--kopia")
    if polecenie is None:
        _zglos_okno_z_innego_pythona()
        # Brak środowiska okna: ramka działa tylko w przeglądarce, więc wystarczy zwykły interpreter.
        polecenie = (sys.executable, str(_RAMKA))
    wynik = subprocess.run(
        (*polecenie, *opcje, "--", *_program_strony(), "--", *_argumenty_strony(wybor, kopia)),
        check=False,
    )
    return wynik.returncode


def _polecenie_ramki() -> tuple[str, ...] | None:
    """Interpreter ramki. `None`, gdy na Linuksie nie ma środowiska okna albo powstało z innej wersji Pythona."""
    if sys.platform == "win32":
        return (sys.executable, "--ramka")
    okno = _katalog_okna()
    interpreter = okno / "bin" / "python"
    if not interpreter.is_file() or not _okno_z_systemowego_pythona(okno):
        return None
    return (str(interpreter), str(_RAMKA))


def _katalog_okna() -> Path:
    # Wybór działa w `<W>/venv/bin/python`, więc `<W>` to dwa poziomy wyżej niż `bin`.
    return Path(sys.executable).parents[2] / "okno"


def _okno_z_systemowego_pythona(okno: Path) -> bool:
    # Porównujemy wydanie X.Y. Poprawki Pythona nie psują środowiska, a po aktualizacji Linuksa zmienia się wydanie.
    # Brak któregokolwiek numeru to brak dowodu zgodności, więc wynik to `False`.
    wersja_okna = _wersja_pyvenv(okno / "pyvenv.cfg")
    wersja_systemu = _wersja_systemowa()
    if wersja_okna is None or wersja_systemu is None:
        return False
    return _wydanie(wersja_okna) == _wydanie(wersja_systemu)


def _wersja_pyvenv(plik: Path) -> str | None:
    """Wersja Pythona, z którego zbudowano środowisko, z klucza `version` w `pyvenv.cfg`. Brak pliku albo klucza to `None`."""
    try:
        wiersze = plik.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for wiersz in wiersze:
        klucz, znak, wartosc = wiersz.partition("=")
        if znak and klucz.strip() == "version":
            return wartosc.strip() or None
    return None


def _wersja_systemowa() -> str | None:
    # Wersję pyta sam interpreter systemowy, bo po aktualizacji Linuksa ścieżka może wskazywać inny Python.
    try:
        wynik = subprocess.run(
            [PYTHON_SYSTEMOWY, "-c", "import platform; print(platform.python_version())"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if wynik.returncode != 0:
        return None
    return wynik.stdout.strip() or None


def _wydanie(wersja: str) -> str:
    return ".".join(wersja.split(".")[:2])


def _zglos_okno_z_innego_pythona() -> None:
    # Środowisko okna istnieje, ale zbudowano je z innej wersji Pythona, więc nie wstanie. Program otwiera się
    # w przeglądarce, a komunikat podaje polecenie, które odtwarza środowisko. Bez pliku nic się nie zgłasza.
    if not (_katalog_okna() / "bin" / "python").is_file():
        return
    ramka.zglos_blad_okna(
        ramka.KOD_BRAK_OKNA,
        f"Środowisko okna jest z innej wersji Pythona niż {PYTHON_SYSTEMOWY}, bo system został zaktualizowany. "
        f"Odtwórz je poleceniem: {POLECENIE_INSTALACJI}. Program otwiera się w przeglądarce.",
    )


def _program_strony() -> tuple[str, ...]:
    """Program bazowy strony, na którym ramka wywołuje też zlecenie ksiąg."""
    if sys.platform == "win32":
        return (str(Path(sys.executable).with_name("eliczydlo.exe")),)
    return (sys.executable, "-m", "eliczydlo.wejscie_cli")


def _argumenty_strony(wybor: WyborProgramu, kopia: bool) -> tuple[str, ...]:
    # Podpolecenie na początku, opcje po nim.
    argumenty = ["strona-lokalna"]
    if wybor.config is not None:
        argumenty += ["--config", str(wybor.config)]
    if wybor.nowe_ksiegi:
        argumenty.append("--nowe-ksiegi")
    if kopia:
        argumenty.append("--kopia")
    return tuple(argumenty)


def _uruchom_dotychczasowy(config: Path | None) -> int:
    polecenie = _polecenie_dotychczasowego(config, sys.platform, getattr(sys, "frozen", False), sys.executable)
    wynik = subprocess.run(polecenie, check=False)
    return wynik.returncode


def _polecenie_dotychczasowego(
    config: Path | None, platforma: str, spakowany: bool, interpreter: str
) -> list[str]:
    # Spakowany program na Windows ma dotychczasowe okno jako osobny plik obok siebie. Ze źródeł działa moduł.
    if platforma == "win32" and spakowany:
        polecenie = [str(Path(interpreter).with_name(NAZWA_DOTYCHCZASOWEGO))]
    else:
        polecenie = [interpreter, "-m", "eliczydlo.gui"]
    if config is not None:
        polecenie += ["--config", str(config)]
    return polecenie


def _okno_osobne() -> bool:
    # Na Windows okno systemowe to MessageBox i WebView2 w tym procesie. Na Linuksie potrzebuje interpretera z GTK.
    return sys.platform != "win32"


class _AwariaOkna(Exception):
    """Okno pomocnicze się nie pokazało albo się wywróciło. Przyczyna jest już na stderr i w okno.log."""


def _okno_w_osobnym_procesie(argumenty: tuple[str, ...], opis: str) -> str:
    """Wynik trybu ramki z wyjścia standardowego, a pusty napis to anulowanie. Bez limitu czasu, bo użytkownik może jeszcze odpowiadać.

    Brak okna i awaria ramki to `_AwariaOkna`, a nie anulowanie. Gdyby wyglądały jednakowo, awaria zakończyłaby start kodem 0, jakby użytkownik nic nie wybrał.
    """
    polecenie = _polecenie_ramki()
    if polecenie is None:
        ramka.zglos_blad_okna(ramka.KOD_BRAK_OKNA, f"{opis} Brak programu okna, bo nie ma środowiska <W>/okno.")
        raise _AwariaOkna()
    wynik = subprocess.run((*polecenie, *argumenty), stdout=subprocess.PIPE, check=False)
    if wynik.returncode == 0:
        return wynik.stdout.decode("utf-8").removesuffix("\n")
    if wynik.returncode != ramka.KOD_BRAK_OKNA:
        ramka.zglos_blad_okna(wynik.returncode, f"{opis} Program okna zakończył się błędem.")
    raise _AwariaOkna()


def _pytaj(tytul: str, tresc: str) -> bool:
    if not _okno_osobne():
        return ramka.zapytaj_systemowo(tytul, tresc)
    return _okno_w_osobnym_procesie(("--pytanie", tytul, tresc), f"{tytul}: {tresc}") == "tak"


def _komunikat(tytul: str, tresc: str) -> None:
    if not _okno_osobne():
        ramka.komunikat_systemowy(tytul, tresc)
        return
    try:
        _okno_w_osobnym_procesie(("--komunikat", tytul, tresc), f"{tytul}: {tresc}")
    except _AwariaOkna:
        # Przyczynę już wypisano na stderr i do okno.log, a wołający kończy start kodem błędu.
        pass


def _wybierz_config() -> Path | None:
    if not _okno_osobne():
        return ramka.wybierz_config_systemowo()
    wynik = _okno_w_osobnym_procesie(("--wybierz-config",), "Wybór configu firmy.")
    return Path(wynik) if wynik else None


def _cel_dalej(stan: Path) -> Path | None:
    """Config dla dotychczasowego programu z `dalej.json` albo `None` przy `nowe_ksiegi`.

    Plik ma dokładnie jeden klucz: `config` (ścieżka) albo `nowe_ksiegi` (true). Strona zapisuje go tuż przed kodem 22.
    """
    plik = stan / NAZWA_DALEJ
    try:
        dane: object = json.loads(plik.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"Strona prosi o dotychczasowy program, a {plik} nie da się odczytać.") from None
    if not isinstance(dane, dict) or len(dane) != 1:
        raise ValueError(f"W {plik} ma być dokładnie jeden klucz: config albo nowe_ksiegi.")
    if "nowe_ksiegi" in dane:
        if dane["nowe_ksiegi"] is not True:
            raise ValueError(f"W {plik} klucz nowe_ksiegi musi mieć wartość true.")
        return None
    config = dane.get("config")
    if not isinstance(config, str) or not config:
        raise ValueError(f"W {plik} klucz config musi być niepustą ścieżką.")
    return Path(config)


def _pokaz_blad_strony(stan: Path, kod: int) -> None:
    # Na Windows program nie ma konsoli, więc komunikat idzie przez okno systemowe.
    log = stan / NAZWA_LOGU_STRONY
    try:
        ogon = log.read_text(encoding="utf-8").splitlines()[-LINII_LOGU:]
    except (OSError, UnicodeDecodeError):
        ogon = ["Log strony nie da się odczytać."]
    tekst = f"Strona lokalna zakończyła się kodem {kod}.\nLog: {log}\n" + "\n".join(ogon)
    _komunikat(ramka.NAZWA, tekst)


def _kopia_przy_starcie(wybor: WyborProgramu, katalog: Path) -> _Start:
    """Pobiera kopię z serwera przy `[okno.kopia]` w trybie serwera.

    Gdy serwer nie odpowiada, a jest ostatnia kopia, pyta, czy otworzyć ją tylko do odczytu, z jej datą.
    """
    ustawienia = _ustawienia_kopii(katalog / NAZWA_PLIKU_OKNA, wybor.config)
    if ustawienia is None:
        return _Start.ZWYKLY
    # Import dopiero tutaj: bez serwera wybór nie ładuje kodu programu.
    from eliczydlo.silnik.odmowa import Odmowa
    from eliczydlo.strona.kopia import ostatnia_kopia_firmy, pobierz_kopie

    try:
        pobierz_kopie(ustawienia)
    except Odmowa as odmowa:
        tekst = f"{odmowa.komunikat} {odmowa.co_dalej}"
        ostatnia = ostatnia_kopia_firmy(ustawienia)
        if ostatnia is None:
            _komunikat(ramka.NAZWA, f"{tekst}\nNie ma kopii do odczytu.")
            return _Start.ZAKONCZ
        pytanie = (
            f"{tekst}\nOstatnia kopia jest z {ostatnia.pobrano:%d.%m.%Y %H:%M}. "
            "Otworzyć ją tylko do odczytu?"
        )
        if _pytaj(ramka.NAZWA, pytanie):
            return _Start.KOPIA
        return _Start.ZAKONCZ
    return _Start.ZWYKLY


def _ustawienia_kopii(plik: Path, config: Path | None) -> UstawieniaKopii | None:
    # Kopia dotyczy tylko trybu serwera i firmy, bo NIP do nazwy kopii bierze się z configu.
    if config is None or not plik.is_file():
        return None
    okno = _czytaj_toml(plik).get("okno", {})
    if not isinstance(okno, dict):
        raise ValueError(f"W {plik} sekcja [okno] nie jest tabelą.")
    sekcja = okno.get("kopia")
    if okno.get("tryb", "lokalny") != TRYB_SERWER or sekcja is None:
        return None
    if not isinstance(sekcja, dict):
        raise ValueError(f"W {plik} sekcja [okno.kopia] nie jest tabelą.")
    pola: dict[str, str] = {}
    for klucz in ("ssh", "host", "polecenie", "katalog"):
        wartosc = sekcja.get(klucz)
        if not isinstance(wartosc, str) or not wartosc:
            raise ValueError(f"W {plik} [okno.kopia] brakuje tekstowego pola {klucz}.")
        pola[klucz] = wartosc
    katalog = Path(pola["katalog"])
    if not katalog.is_absolute():
        raise ValueError(f"W {plik} [okno.kopia] katalog musi być ścieżką bezwzględną.")
    from eliczydlo.strona.kopia import UstawieniaKopii

    return UstawieniaKopii(
        ssh=pola["ssh"],
        host=pola["host"],
        polecenie=pola["polecenie"],
        katalog=katalog,
        config=config,
    )


def wejscie() -> None:
    # Punkt wejścia `eliczydlo-okno` wywołuje funkcję bez argumentów, więc argv bierze ona sama.
    raise SystemExit(main(sys.argv[1:]))


if __name__ == "__main__":
    wejscie()
