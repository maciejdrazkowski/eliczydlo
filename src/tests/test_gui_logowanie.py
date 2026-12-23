"""Log plikowy z rotacją + `sys.excepthook` (:
"pythonw zjada wyjścia" — dlatego to jest w, nie w ). Wymuszony
wyjątek MUSI trafić do pliku log I do wywołania okna błędu — to
sprawdzają te dwa testy niezależnie.

`qt_no_exception_capture`: te testy wołają `sys.excepthook`
RĘCZNIE, żeby wymusić dokładnie tę ścieżkę, którą przechodzi
nieobsłużony wyjątek pod `pythonw` — ale nasz hook (`zainstaluj_
excepthook`) na końcu woła ŁAŃCUCHOWO poprzedni `sys.excepthook`, a
tym poprzednim jest hook pytest-qt, który każdy przechwycony wyjątek
zamienia w failure testu (`pytestqt.exceptions`). To jest mechanizm
pytest-qt do łapania awarii W PRAWDZIWYCH callbackach Qt — nie ma
zastosowania tutaj, gdzie wyjątek jest CELOWYM materiałem testowym, nie
awarią."""

from __future__ import annotations

import logging
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from eliczydlo.gui import logowanie


@pytest.fixture
def logger_wyczyszczony():
    """`skonfiguruj_logowanie` jest idempotentne, ale root logger
    zostaje między testami (moduł `logging` jest globalny) — usuń
    handlery dodane w tym module PO teście, żeby kolejne testy (i
    reszta suite'u) nie pisały do pliku log z poprzedniego uruchomienia.
    Przywraca też `sys.excepthook` — `zainstaluj_excepthook` podmienia go
    globalnie, co nie może przeciekać do kolejnych testów."""
    hook_przed = sys.excepthook
    root = logging.getLogger()
    handlery_przed = list(root.handlers)
    yield
    sys.excepthook = hook_przed
    for h in list(root.handlers):
        if h not in handlery_przed:
            root.removeHandler(h)
            h.close()


@pytest.mark.qt_no_exception_capture
def test_wymuszony_wyjatek_trafia_do_pliku_log(tmp_path, logger_wyczyszczony):
    katalog_log = tmp_path / "logi"
    sciezka = logowanie.skonfiguruj_logowanie(katalog_log)

    logowanie.zainstaluj_excepthook(lambda t, w, tb: None)

    try:
        raise ValueError("wymuszony błąd testowy — antena diagnostyki")
    except ValueError:
        sys.excepthook(*sys.exc_info())

    tresc = sciezka.read_text(encoding="utf-8")
    assert "wymuszony błąd testowy" in tresc
    assert "ValueError" in tresc
    assert "CRITICAL" in tresc


@pytest.mark.qt_no_exception_capture
def test_wymuszony_wyjatek_woluje_okno_bledu(tmp_path, logger_wyczyszczony):
    logowanie.skonfiguruj_logowanie(tmp_path / "logi")

    wolane = []
    logowanie.zainstaluj_excepthook(lambda t, w, tb: wolane.append((t, w, tb)))

    try:
        raise RuntimeError("drugi wymuszony błąd")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())

    assert len(wolane) == 1
    typ, wartosc, _tb = wolane[0]
    assert typ is RuntimeError
    assert "drugi wymuszony błąd" in str(wartosc)


def test_znajdz_katalog_logow_respektuje_zmienna_srodowiskowa(tmp_path, monkeypatch):
    """Zob. (`BazaError` z kodem `baza.zapis_do_produkcji_w_testach`,
    docstring): izolowane uruchomienie z jawnie wskazanym `config.toml`
    NIE może wylądować logiem w prawdziwym repo znalezionym samym
    przeszukiwaniem w górę od lokalizacji pakietu."""
    config_izolowany = tmp_path / "izolowany" / "config.toml"
    config_izolowany.parent.mkdir(parents=True)
    config_izolowany.write_text("[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = 'schtasks'\n\n[firma]\n", encoding="utf-8")

    monkeypatch.setenv("ELICZYDLO_CONFIG", str(config_izolowany))

    katalog = logowanie.znajdz_katalog_logow()
    assert katalog == config_izolowany.parent / "dane" / "logi"


@pytest.mark.qt_no_exception_capture
def test_okno_bledu_ktore_samo_rzuca_nie_gubi_logu(tmp_path, logger_wyczyszczony):
    """`pokaz_okno_bledu` samo rzucające wyjątkiem NIE może ukryć
    oryginalnego logu — `zainstaluj_excepthook` łapie to osobno."""
    sciezka = logowanie.skonfiguruj_logowanie(tmp_path / "logi")

    def okno_ktore_pada(t, w, tb):
        raise RuntimeError("okno błędu samo się wywróciło")

    logowanie.zainstaluj_excepthook(okno_ktore_pada)

    try:
        raise ValueError("oryginalny błąd")
    except ValueError:
        sys.excepthook(*sys.exc_info())  # nie może podnieść wyjątku dalej

    tresc = sciezka.read_text(encoding="utf-8")
    assert "oryginalny błąd" in tresc


def test_awaria_importu_aplikacji_zostawia_slad_w_logu(tmp_path):
    """Start `python -m eliczydlo.gui` w procesie, w którym import `gui.aplikacja` pada (moduł domenowy
    nie wstaje): log i `excepthook` są zakładane PRZED tym importem, więc `gui.log` ma wyjątek. Dane
    fikcyjne: pusty `config.toml` tylko po to, żeby log trafił do `tmp_path/dane/logi`."""
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    kod = (
        "import runpy, sys\n"
        "sys.modules['eliczydlo.gui.aplikacja'] = None\n"
        "runpy.run_module('eliczydlo.gui', run_name='__main__')\n"
    )
    src = Path(logowanie.__file__).resolve().parents[2]
    srodowisko = {**os.environ, "ELICZYDLO_CONFIG": str(config), "PYTHONPATH": str(src)}
    wynik = subprocess.run(
        [sys.executable, "-c", kod], env=srodowisko, capture_output=True, text=True, timeout=120
    )

    assert wynik.returncode != 0
    tresc = (tmp_path / "dane" / "logi" / "gui.log").read_text(encoding="utf-8")
    assert "Nieobsłużony wyjątek" in tresc
    assert "eliczydlo.gui.aplikacja" in tresc


class _HandlerBezPrawaZapisu:
    """Fabryka handlera, który odmawia zapisu w podanych katalogach. Podklasa `RotatingFileHandler`,
    nie funkcja: `_zainstaluj_handler` robi `isinstance(..., RotatingFileHandler)`. Zapis podmieniony
    w konstruktorze, nie przez chmod, bo CI bywa rootem i wtedy chmod nie odmawia zapisu."""

    def __init__(self, *zablokowane: Path) -> None:
        self._zablokowane = zablokowane

    def klasa(self) -> type:
        zablokowane = self._zablokowane

        class _Handler(logowanie.RotatingFileHandler):
            def __init__(self, sciezka, *args, **kwargs):
                if Path(sciezka).parent in zablokowane:
                    raise PermissionError(13, "Brak prawa zapisu", str(sciezka))
                super().__init__(sciezka, *args, **kwargs)

        return _Handler


@pytest.fixture
def zapasowy_katalog(tmp_path, monkeypatch):
    """Katalog zapasowy tego uruchomienia kieruje do `tmp_path`, żeby test nie dotykał prawdziwego `/tmp`.
    Zwraca katalog, który `mkdtemp` zakłada."""
    zapasowy = tmp_path / "zapasowy"
    zapasowy.mkdir(mode=0o700)
    monkeypatch.setattr(logowanie, "_katalog_zapasowy_uruchomienia", None)
    monkeypatch.setattr(logowanie.tempfile, "mkdtemp", lambda prefix: str(zapasowy))
    monkeypatch.setattr(logowanie, "_awaria_zapisu", None)
    return zapasowy


def test_brak_prawa_zapisu_do_katalogu_logow_idzie_do_zapasowego(tmp_path, monkeypatch, logger_wyczyszczony, zapasowy_katalog):
    """Brak prawa zapisu do `dane/logi` nie zamyka startu: log idzie do katalogu zapasowego konta,
    a awaria zostaje do pokazania oknu i do wiersza ostrzeżenia z jego ścieżką pliku logu."""
    katalog_dane = tmp_path / "dane" / "logi"
    monkeypatch.setattr(logowanie, "RotatingFileHandler", _HandlerBezPrawaZapisu(katalog_dane).klasa())

    sciezka = logowanie.skonfiguruj_logowanie(katalog_dane)

    assert sciezka == zapasowy_katalog / "gui.log"
    awaria = logowanie.awaria_zapisu_logu()
    assert awaria is not None
    assert awaria[0] == katalog_dane
    assert isinstance(awaria[1], PermissionError)
    assert logowanie.plik_logu_programu() == sciezka
    logging.getLogger(logowanie.LOGGER_NAZWA).info("wpis po awarii")
    tresc = sciezka.read_text(encoding="utf-8")
    assert "wpis po awarii" in tresc
    assert f"Brak prawa zapisu do {katalog_dane}" in tresc

    logowanie.skonfiguruj_logowanie(tmp_path / "zapisowy")
    assert logowanie.awaria_zapisu_logu() is None


def test_brak_zapisu_w_obu_miejscach_nie_zatrzymuje_startu(tmp_path, monkeypatch, logger_wyczyszczony, zapasowy_katalog):
    """Gdy nie daje się pisać ani do `dane/logi`, ani do katalogu zapasowego, `skonfiguruj_logowanie`
    nie rzuca wyjątku: zwraca `None`, awaria niesie przyczynę, a `plik_logu_programu` jest `None`."""
    katalog_dane = tmp_path / "dane" / "logi"
    monkeypatch.setattr(
        logowanie, "RotatingFileHandler", _HandlerBezPrawaZapisu(katalog_dane, zapasowy_katalog).klasa()
    )

    sciezka = logowanie.skonfiguruj_logowanie(katalog_dane)

    assert sciezka is None
    awaria = logowanie.awaria_zapisu_logu()
    assert awaria is not None
    assert awaria[0] == katalog_dane
    assert logowanie.plik_logu_programu() is None


@pytest.mark.skipif(sys.platform == "win32", reason="prawa katalogu 0700 dotyczą Linuksa")
def test_katalog_zapasowy_jest_prywatny_dla_konta(tmp_path, monkeypatch, logger_wyczyszczony):
    """Katalog zapasowy zakładany naprawdę przez `tempfile.mkdtemp` ma prawa 0700 i prefiks programu,
    a nie stałą nazwę w `/tmp`, którą mógłby założyć inny użytkownik."""
    monkeypatch.setattr(logowanie, "_katalog_zapasowy_uruchomienia", None)
    monkeypatch.setattr(logowanie.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(logowanie, "_awaria_zapisu", None)
    katalog_dane = tmp_path / "dane" / "logi"
    monkeypatch.setattr(logowanie, "RotatingFileHandler", _HandlerBezPrawaZapisu(katalog_dane).klasa())

    sciezka = logowanie.skonfiguruj_logowanie(katalog_dane)

    zapasowy = sciezka.parent
    assert zapasowy.name.startswith("eliczydlo-gui-logi-")
    assert zapasowy.parent == tmp_path
    assert stat.S_IMODE(zapasowy.stat().st_mode) == 0o700


def test_katalog_zapasowy_jest_jeden_na_uruchomienie(tmp_path, monkeypatch, logger_wyczyszczony, zapasowy_katalog):
    """Dwa wywołania startu w jednym uruchomieniu (`zainstaluj_wczesnie` i `uruchom`) idą do tego
    samego katalogu zapasowego, a `mkdtemp` woła się tylko raz."""
    katalog_dane = tmp_path / "dane" / "logi"
    monkeypatch.setattr(logowanie, "RotatingFileHandler", _HandlerBezPrawaZapisu(katalog_dane).klasa())
    wolania: list[str] = []
    monkeypatch.setattr(logowanie.tempfile, "mkdtemp", lambda prefix: wolania.append(prefix) or str(zapasowy_katalog))

    pierwszy = logowanie.skonfiguruj_logowanie(katalog_dane)
    drugi = logowanie.skonfiguruj_logowanie(katalog_dane)

    assert pierwszy == drugi == zapasowy_katalog / "gui.log"
    assert len(wolania) == 1
