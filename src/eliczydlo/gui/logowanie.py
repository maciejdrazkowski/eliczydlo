
"""Log plikowy z rotacją + `sys.excepthook` (:
"`pythonw` zjada wyjścia" — przy starcie bez konsoli `sys.stdout` jest
`None`, więc ostrzeżenia drukowane w domenie znikają bezgłośnie, a
nieobsłużony wyjątek znika CAŁKOWICIE, bez śladu. "Aplikacja nie może
istnieć wcześniej niż jej diagnostyka" — dlatego to jest wywoływane jako
zupełnie pierwsza rzecz w `gui/__main__.py`, przed importem czegokolwiek
domenowego (żeby awaria samego `core.config.wczytaj` też trafiła do
logu, nie zniknęła).

Lokalizacja pliku log jest infrastrukturą GUI, nie regułą księgową —
`znajdz_katalog_logow` sprawdza zmienną środowiskową
`ELICZYDLO_CONFIG` (ta sama, którą priorytetyzuje `core.config.wczytaj`;
log trafia obok wskazanego pliku, także gdy go jeszcze nie ma),
a dopiero potem `core.config.znajdz_katalog_glowny` (funkcja narzędziowa
bez logiki domenowej: szuka `config.toml` w górę od ścieżki), z
awaryjnym fallbackiem do katalogu tymczasowego systemu, gdyby repo nie
dało się zlokalizować."""

from __future__ import annotations

from eliczydlo.bledy import KonfiguracjaError

import logging
import os
import sys
import tempfile
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

_NAZWA_PLIKU_LOG = "gui.log"
_MAX_BYTES = 2 * 1024 * 1024
_LICZBA_KOPII = 5

LOGGER_NAZWA = "eliczydlo.gui"

_hook_eliczydla = None
_pokaz_okno_bledu = None


def znajdz_katalog_logow() -> Path:
    """`<katalog_glowny_repo>/dane/logi`, z fallbackiem do katalogu
    tymczasowego systemu, jeśli repo nie da się zlokalizować (np.
    `config.toml` usunięty/przeniesiony — log MUSI powstać mimo to).

    Log jest konfigurowany PRZED `core.config.wczytaj` (docstring
    modułu: diagnostyka nie może istnieć później niż reszta aplikacji),
    więc nie ma jeszcze wczytanej `Konfiguracja` ani jej jawnej
    `sciezka_config`/`katalog_glowny` — ale zmienna środowiskowa
    `ELICZYDLO_CONFIG` (`core.config.ZMIENNA_SRODOWISKOWA_CONFIG`) JEST
    dostępna bez wczytywania czegokolwiek, więc sprawdzana jest tu w tej
    samej kolejności pierwszeństwa co w `wczytaj` — inaczej log
    izolowanego uruchomienia (np. z jawnie wskazanym `config.toml` w
    katalogu tymczasowym) trafiałby do PRAWDZIWEGO repo, znalezionego
    przez samo przeszukiwanie w górę od lokalizacji pakietu (dokładnie
    ten sam rodzaj pomyłki, który opisuje
    `BazaError` z kodem `baza.zapis_do_produkcji_w_testach`)."""
    from eliczydlo.core import config as core_config

    # Zmienna wyznacza katalog logu także wtedy, gdy wskazanego pliku jeszcze
    # nie ma: instalator ustawia ją na miejsce przyszłego configu, a start bez
    # configu (pierwsze uruchomienie) ma zostawić ślad właśnie tam, nie w
    # katalogu zapasowym.
    wskazany = os.environ.get(core_config.ZMIENNA_SRODOWISKOWA_CONFIG)
    if wskazany:
        return Path(wskazany).parent / "dane" / "logi"

    try:
        root = core_config.znajdz_katalog_glowny()
    except KonfiguracjaError:
        return _katalog_zapasowy()
    return root / "dane" / "logi"


#: Prefiks katalogu zapasowego. Katalog zakłada `tempfile.mkdtemp`, więc należy do tego konta
#: i ma prawa 0700. Stała nazwa w `/tmp` pozwoliłaby innemu kontu założyć ją pierwszemu i
#: podpiąć `gui.log` pod cudzy plik.
_PREFIKS_KATALOGU_ZAPASOWEGO = "eliczydlo-gui-logi-"

#: Katalog zapasowy na czas jednego uruchomienia: zakładany najwyżej raz, potem wspólny dla
#: wszystkich wywołań startu. `None`, dopóki nikt go nie potrzebował.
_katalog_zapasowy_uruchomienia: Path | None = None

#: Ostatnia awaria zapisu do katalogu logów: (katalog, przyczyna) albo `None`, gdy log
#: zapisuje się tam, gdzie miał. Okno pokazuje ją użytkownikowi.
_awaria_zapisu: tuple[Path, OSError] | None = None


def _katalog_zapasowy() -> Path:
    """Katalog zapasowy tego uruchomienia (0700, należy do konta). Zakładany przy pierwszej potrzebie."""
    global _katalog_zapasowy_uruchomienia
    if _katalog_zapasowy_uruchomienia is None:
        _katalog_zapasowy_uruchomienia = Path(
            tempfile.mkdtemp(prefix=_PREFIKS_KATALOGU_ZAPASOWEGO)
        )
    return _katalog_zapasowy_uruchomienia


def awaria_zapisu_logu() -> tuple[Path, OSError] | None:
    """Katalog logów, którego nie dało się zapisać, i przyczyna. `None`, gdy log zapisuje się normalnie."""
    return _awaria_zapisu


def plik_logu_programu() -> Path | None:
    """Ścieżka pliku logu, który aktualnie zapisuje program, albo `None`, gdy żaden handler nie działa."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename).name == _NAZWA_PLIKU_LOG:
            return Path(handler.baseFilename)
    return None


def _zainstaluj_handler(katalog: Path) -> Path:
    """Handler pliku logów w `katalog`. Rzuca `OSError`, gdy katalog albo plik nie daje się zapisać."""
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka = katalog / _NAZWA_PLIKU_LOG

    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == sciezka:
            return sciezka  # już skonfigurowane

    handler = RotatingFileHandler(
        sciezka, maxBytes=_MAX_BYTES, backupCount=_LICZBA_KOPII, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    )
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
    return sciezka


def skonfiguruj_logowanie(katalog: Path | None = None) -> Path | None:
    """Instaluje `RotatingFileHandler` na loggerze `eliczydlo.gui` (i
    na root loggerze, żeby ostrzeżenia z modułów domenowych też trafiały
    do pliku, nie tylko na `stdout`, którego pod `pythonw` nie ma).
    Zwraca ścieżkę do pliku log albo `None`, gdy nie da się zapisać nigdzie: wtedy
    `awaria_zapisu_logu()` niesie przyczynę i start idzie dalej bez pliku log. Idempotentne:
    wywołanie drugi raz nie dokłada drugiego handlera.

    Gdy katalog logów nie daje się zapisać, log idzie do katalogu zapasowego tego konta
    (`_katalog_zapasowy`). Start nie może przez to paść przed pierwszym oknem."""
    global _awaria_zapisu

    katalog = katalog or znajdz_katalog_logow()
    try:
        sciezka = _zainstaluj_handler(katalog)
    except OSError as blad:
        poprzednio = _awaria_zapisu
        _awaria_zapisu = (katalog, blad)
        try:
            sciezka = _zainstaluj_handler(_katalog_zapasowy())
        except OSError as blad_zapasowy:
            _awaria_zapisu = (katalog, blad_zapasowy)
            return None
        # Drugie wywołanie (z `gui.aplikacja`) trafia w tę samą awarię: ostrzeżenie idzie raz.
        if poprzednio is None or poprzednio[0] != katalog:
            logging.getLogger(LOGGER_NAZWA).warning(
                "Brak prawa zapisu do %s (%s). Plik logu programu zapisuje się w %s.", katalog, blad, sciezka
            )
        return sciezka
    _awaria_zapisu = None
    return sciezka


def zainstaluj_excepthook(pokaz_okno_bledu=None) -> None:
    """Instaluje `sys.excepthook`, który loguje KAŻDY nieobsłużony
    wyjątek do pliku PRZED jakąkolwiek próbą pokazania okna — pod
    `pythonw` to jedyny ślad, jaki po takim wyjątku zostaje.

    `pokaz_okno_bledu`: opcjonalny callable(typ, wartość, traceback)
    wołany PO zalogowaniu — `gui.aplikacja` podłącza tu okno błędu Qt.
    Sam ten moduł nie importuje Qt, żeby dało się go przetestować (i
    użyć w `__main__.py`, patrz docstring modułu) bez `QApplication`.

    Hook jest jeden. Kolejne wywołanie tylko podmienia okno błędu: dwa
    łańcuchowane hooki zapisałyby ten sam wyjątek w logu dwa razy."""
    global _pokaz_okno_bledu, _hook_eliczydla
    _pokaz_okno_bledu = pokaz_okno_bledu
    if _hook_eliczydla is not None and sys.excepthook is _hook_eliczydla:
        return
    poprzedni_hook = sys.excepthook

    def _hook(
        typ: type[BaseException],
        wartosc: BaseException,
        tb: TracebackType | None,
    ) -> None:
        logger = logging.getLogger(LOGGER_NAZWA)
        try:
            logger.critical(
                "Nieobsłużony wyjątek: %s",
                "".join(traceback.format_exception(typ, wartosc, tb)),
            )
        except Exception:
            pass  # logowanie NIE może samo wywrócić obsługi wyjątku

        okno_bledu = _pokaz_okno_bledu
        if okno_bledu is not None:
            try:
                okno_bledu(typ, wartosc, tb)
            except Exception:
                logging.getLogger(LOGGER_NAZWA).critical(
                    "Okno błędu samo rzuciło wyjątkiem podczas obsługi "
                    "nieobsłużonego wyjątku powyżej.",
                    exc_info=True,
                )

        poprzedni_hook(typ, wartosc, tb)

    _hook_eliczydla = _hook
    sys.excepthook = _hook


def zainstaluj_wczesnie() -> Path | None:
    """Log i `excepthook` bez okna, przed importem `gui.aplikacja`: jej moduły ciągną domenę i Qt,
    więc awaria ich importu musi już mieć ślad w `gui.log`. Okno błędu podłącza później
    `uruchom` przez `zainstaluj_excepthook`."""
    sciezka = skonfiguruj_logowanie()
    zainstaluj_excepthook()
    return sciezka
