"""Bootstrap aplikacji: log + `excepthook` PIERWSZE (:
"aplikacja nie może istnieć wcześniej niż jej diagnostyka"), potem
wczytanie konfiguracji, potem wątek roboczy (`WatekBazy` na lokalnej bazie albo
`WatekZdalny` na kopii z serwera, gdy config ma `[zdalny]`) — dopiero po
jego sygnale `gotowy`/`blad_startu` pokazywane jest główne okno albo
ekran awaryjny ("Uszkodzona lub nieobecna baza przy
starcie")."""

from __future__ import annotations

import argparse
import logging
import sys
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.gui import logowanie, styl
from eliczydlo.gui.dialogi import pokaz_blad_domenowy, pokaz_blad_krytyczny
from eliczydlo.gui.ekran_awaryjny import EkranAwaryjny
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.watek_zdalny import utworz_watek

_ORGANIZACJA = "kowalski.example"
_APLIKACJA = "eliczydlo-gui"


def _zaloguj_i_zbuduj_ekran_awaryjny(wyjatek: BaseException, sciezka_log) -> EkranAwaryjny:
    """Awaria startu (`core.config.wczytaj` albo `WatekBazy.blad_startu`
    — baza brakująca/uszkodzona, config.toml nieznaleziony) jest ZŁAPANA
    wcześniej (`try/except` tutaj, `watek_bazy.run`), więc omija
    `sys.excepthook` i `logowanie.zainstaluj_excepthook` — bez jawnego
    logowania w tym miejscu nie zostawiłaby ŻADNEGO wpisu w pliku log,
    mimo że ekran awaryjny i tak by się pokazał.
     Start przez `pythonw` na uszkodzonej bazie pokazał
    okno poprawnie, ale `gui.log` zostawał pusty (0 B) — plan wymagał
    obu, nie tylko okna."""
    logging.getLogger(logowanie.LOGGER_NAZWA).critical(
        "Start aplikacji przerwany: %s",
        "".join(traceback.format_exception(type(wyjatek), wyjatek, wyjatek.__traceback__)),
    )
    return EkranAwaryjny(wyjatek, sciezka_log)


def _wskazany_config(argv_bez_nazwy_programu: list[str]) -> Path | None:
    """Wyodrębnia `--config PATH` z argv okna, symetrycznie do `--config`
    w CLI (`eliczydlo/__main__.py::_uruchom`, ten sam parametr trafia
    potem do `core_config.wczytaj(sciezka_config=...)`, gdzie ma
    pierwszeństwo przed `ELICZYDLO_CONFIG` — patrz `core/config.py:
    wczytaj` docstring, punkt 1 kolejności).

    `parse_known_args`, nie `parse_args`: argv niesie też flagi samego
    Qt (np. `-style`, `-platform`) — ten parser ma je zignorować, nie
    odrzucić błędem `unrecognized arguments`."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", type=Path, default=None, metavar="PATH")
    znane, _nierozpoznane = parser.parse_known_args(argv_bez_nazwy_programu)
    return znane.config


def _pokaz_ekran_awaryjny(wyjatek: BaseException, sciezka_log, uchwyty: dict[str, object]) -> None:
    """Zaloguj awarię startu i pokaż ekran awaryjny. Config podany na ekranie
    (przy braku configu: wskazany albo świeżo założony) wraca do startu."""
    ekran = _zaloguj_i_zbuduj_ekran_awaryjny(wyjatek, sciezka_log)
    uchwyty["ekran_awaryjny"] = ekran
    ekran.config_wskazany.connect(
        lambda sciezka: _start_z_wskazanego_configu(ekran, sciezka, sciezka_log, uchwyty)
    )
    ekran.show()


def _pokaz_okno_glowne(okno: object) -> None:
    """Pokazuje okno główne i zostawia ślad w gui.log. Sam żywy proces nie mówi,
    że okno się pokazało, więc test dymny instalatora czyta ten wpis."""
    okno.show()  # type: ignore[attr-defined]
    logging.getLogger(logowanie.LOGGER_NAZWA).info("Okno główne pokazane.")


def _wystartuj(cfg, sciezka_log, uchwyty: dict[str, object]) -> None:
    """Start okna na wczytanym configu: wątek bazy, przełącznik podmiotu i
    sygnały, które pokażą okno główne albo ekran awaryjny."""
    watek = utworz_watek(cfg)

    # Przełącznik podmiotu jest WŁAŚCICIELEM kontekstu okna:
    # trzyma aktualny `cfg`, wątek, stan i okno, i wymienia całą czwórkę
    # przy przełączeniu firmy. Stąd `StanAplikacji` i `OknoGlowne` nie
    # powstają już tutaj — powstawałyby w dwóch miejscach (start i
    # przełączenie), a wtedy okno po przełączeniu różniłoby się od okna
    # po starcie dokładnie tym, o czym ktoś zapomniał.
    przelacznik = PrzelacznikPodmiotu(cfg, watek)

    uchwyty["przelacznik"] = przelacznik

    def _na_gotowy() -> None:
        przelacznik.zbuduj_okno()

    def _na_okno(okno: object) -> None:
        uchwyty["okno"] = okno
        _pokaz_okno_glowne(okno)

    def _na_blad_startu(wyjatek: BaseException) -> None:
        _pokaz_ekran_awaryjny(wyjatek, sciezka_log, uchwyty)

    def _na_nieudane_przelaczenie(wyjatek: BaseException) -> None:
        """Dwa różne stany pod jednym sygnałem — rozróżnione stanem okna, nie typem
        wyjątku, bo `OknoError` pada w obu.

        Stare okno jeszcze stoi (`przelacznik.okno` to nie `None`): odmowa
        PRZED rozbiórką (rejestr nie zna NIP-u, config nie do wczytania,
        config opisuje inną firmę). Stare okno pracuje dalej, więc wystarczy
        komunikat. Okna nie ma, bo przełącznik już je rozebrał: wtedy każdy
        wyjątek, także `OknoError` z awarii startu drugiej bazy (zdalnej też),
        jest awarią startu, więc jedyną uczciwą odpowiedzią jest ekran awaryjny."""
        okno = przelacznik.okno
        if okno is not None:
            pokaz_blad_domenowy(okno, wyjatek)  # type: ignore[arg-type]
            return
        uchwyty.pop("okno", None)
        _na_blad_startu(wyjatek)

    watek.gotowy.connect(_na_gotowy)
    watek.blad_startu.connect(_na_blad_startu)
    przelacznik.okno_zbudowane.connect(_na_okno)
    przelacznik.przelaczenie_nieudane.connect(_na_nieudane_przelaczenie)
    watek.start()


def _start_z_wskazanego_configu(ekran, sciezka, sciezka_log, uchwyty: dict[str, object]) -> None:
    """Ekran awaryjny podał config (wskazany albo świeżo założony): ta sama
    próba wczytania co przy zwykłym starcie. Odmowa zostaje na ekranie i w
    logu; sukces chowa ekran (nie zamyka go: zamknięcie ostatniego okna
    skończyłoby program, zanim pokaże się okno główne)."""
    from eliczydlo.core import config as core_config

    try:
        cfg = core_config.wczytaj(sciezka_config=sciezka)
    except KonfiguracjaError as e:
        logging.getLogger(logowanie.LOGGER_NAZWA).error(
            "Config wskazany na ekranie awaryjnym nie dał się wczytać: %s", e
        )
        ekran.pokaz_komunikat(f"Nie udało się wczytać {sciezka}: {e}")
        return
    ekran.hide()
    _wystartuj(cfg, sciezka_log, uchwyty)


def uruchom(argv: list[str] | None = None) -> int:
    sciezka_log = logowanie.skonfiguruj_logowanie()

    argv_pelne = argv if argv is not None else sys.argv
    sciezka_config = _wskazany_config(argv_pelne[1:])

    app = QApplication(argv_pelne)
    app.setOrganizationName(_ORGANIZACJA)
    app.setApplicationName(_APLIKACJA)
    # Arkusz stylów PRZED zbudowaniem jakiegokolwiek okna (sekcja "Co
    # zbudować" pkt 2 zadania stylu) — inaczej pierwsze widżety
    # narysowałyby się domyślnym, bezstylowym wyglądem Qt.
    app.setStyleSheet(styl.arkusz())

    logowanie.zainstaluj_excepthook(
        lambda typ, wartosc, tb: pokaz_blad_krytyczny(typ, wartosc, tb, sciezka_log)
    )

    # Import odroczony: samo wczytanie config.toml nie potrzebuje Qt,
    # ale importuje moduły domenowe (tomllib) — trzymane obok reszty
    # importów domenowych, nie na górze pliku GUI, dla spójności ze
    # wzorcem CLI (`__main__.py::_otworz_baze`).
    from eliczydlo.core import config as core_config

    # Referencje trzymane w zamknięciu (closure), żeby Python nie
    # zebrał okna/ekranu jako śmieć zaraz po `show` — `QApplication`
    # sam nie trzyma referencji do okien najwyższego poziomu.
    uchwyty: dict[str, object] = {}

    try:
        cfg = core_config.wczytaj(sciezka_config=sciezka_config)
    except KonfiguracjaError as e:
        _pokaz_ekran_awaryjny(e, sciezka_log, uchwyty)
    else:
        _wystartuj(cfg, sciezka_log, uchwyty)

    kod_wyjscia = app.exec()

    # `przelacznik.watek`, nie `watek`: po przełączeniu podmiotu wątek
    # startowy już nie żyje, a żyje ten otwarty na drugiej bazie.
    przelacznik = uchwyty.get("przelacznik")
    if isinstance(przelacznik, PrzelacznikPodmiotu):
        przelacznik.watek.zatrzymaj()
        przelacznik.watek.wait()
    return kod_wyjscia
