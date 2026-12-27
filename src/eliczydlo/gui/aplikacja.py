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

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import isValid

import eliczydlo.faktury
from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.gui import logowanie, styl
from eliczydlo.gui.dialogi import pokaz_blad_domenowy, pokaz_blad_krytyczny
from eliczydlo.gui.ekran_awaryjny import EkranAwaryjny
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.watek_zdalny import utworz_watek

_ORGANIZACJA = "kowalski.example"
_APLIKACJA = "eliczydlo-gui"

#: Kroje z repo, których używa okno. Pogrubienie to osobny plik, nie syntetyczne
#: podbicie Qt, więc `SemiBold` musi być zarejestrowany obok `Regular`.
_CZCIONKI = ("IBMPlexSans-Regular.ttf", "IBMPlexSans-SemiBold.ttf")


def _wczytaj_czcionki() -> None:
    """Rejestruje IBM Plex Sans z katalogu `faktury/czcionki`, żeby okno wyglądało
    tak samo na każdym systemie. Plik, którego Qt nie przyjmie, nie zatrzymuje
    startu: program zostaje przy systemowym kroju, a ostrzeżenie idzie do logu."""
    katalog = Path(eliczydlo.faktury.__file__).parent / "czcionki"
    for nazwa in _CZCIONKI:
        sciezka = katalog / nazwa
        if QFontDatabase.addApplicationFont(str(sciezka)) == -1:
            logging.getLogger(logowanie.LOGGER_NAZWA).warning(
                "Nie wczytano czcionki %s, okno użyje systemowego kroju.", sciezka
            )


def _zaloguj_i_zbuduj_ekran_awaryjny(
    wyjatek: BaseException, sciezka_log, sciezka_config: Path | None = None
) -> EkranAwaryjny:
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
    return EkranAwaryjny(wyjatek, sciezka_log, sciezka_config=sciezka_config)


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


def _pokaz_ekran_awaryjny(
    wyjatek: BaseException, sciezka_log, uchwyty: dict[str, object], sciezka_config: Path | None = None
) -> None:
    """Zaloguj awarię startu i pokaż ekran awaryjny. Config podany na ekranie
    (przy braku configu: wskazany albo świeżo założony) wraca do startu.
    `sciezka_config` to plik, którego dotyczy odmowa, jeśli wołający go zna."""
    ekran = _zaloguj_i_zbuduj_ekran_awaryjny(wyjatek, sciezka_log, sciezka_config)
    uchwyty["ekran_awaryjny"] = ekran
    ekran.config_wskazany.connect(
        lambda sciezka: _start_z_wskazanego_configu(ekran, sciezka, sciezka_log, uchwyty)
    )
    ekran.show()
    _pokaz_ostrzezenie_logu(ekran, uchwyty)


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
        # Błąd ustawień wykryty dopiero przy budowie okna (brak `[dzialalnosc] data_rozpoczecia`)
        # to odmowa configu tak samo jak przy wczytaniu: ekran „Błąd w config.toml” ze ścieżką.
        # Inne wyjątki zostają tam, gdzie były, i idą do ogólnego okna błędu.
        try:
            przelacznik.zbuduj_okno()
        except KonfiguracjaError as wyjatek:
            # Wątek startowy już działa (przyszło `gotowy`), a ekran zaraz zbuduje nowy przez
            # `_start_z_wskazanego_configu`. Stary zatrzymujemy, żeby nie został w biegu bez właściciela.
            przelacznik.watek.zatrzymaj()
            przelacznik.watek.wait()
            _na_blad_startu(wyjatek, cfg.plik_config)

    def _na_okno(okno: QWidget) -> None:
        uchwyty["okno"] = okno
        _pokaz_okno_glowne(okno)
        _pokaz_ostrzezenie_logu(okno, uchwyty)

    def _na_blad_startu(wyjatek: BaseException, sciezka_config: Path | None = None) -> None:
        _pokaz_ekran_awaryjny(wyjatek, sciezka_log, uchwyty, sciezka_config)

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
            pokaz_blad_domenowy(okno, wyjatek)
            return
        uchwyty.pop("okno", None)
        # Config, który się nie otworzył, to config drugiej firmy (`przelacznik.cfg` ustawiony przed startem
        # jej wątku), więc ekran pokazuje jego plik, a nie plik firmy, którą właśnie zamknięto.
        _na_blad_startu(wyjatek, przelacznik.cfg.plik_config)

    watek.gotowy.connect(_na_gotowy)
    # Config tego wątku jest tym, który odmówił przy starcie na bazie (np. brak `[baza]`),
    # więc jego plik idzie na ekran jako plik do poprawienia.
    watek.blad_startu.connect(lambda wyjatek: _na_blad_startu(wyjatek, cfg.plik_config))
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


def _plik_po_bledzie(sciezka_config: Path | None) -> Path | None:
    """Plik configu, który `wczytaj` właśnie odrzucił, dla ekranu awaryjnego. Gdy nawet
    ustalenie pliku się nie udaje (brak configu), nie ma czego pokazać: `None`."""
    from eliczydlo.core import config as core_config

    try:
        _katalog, sciezka = core_config.katalog_i_plik_configu(sciezka_config=sciezka_config)
    except KonfiguracjaError:
        return None
    return sciezka


def _pokaz_ostrzezenie_logu(okno: QWidget, uchwyty: dict[str, object]) -> None:
    """Ostrzeżenie o braku prawa zapisu do katalogu logów, najwyżej raz na uruchomienie.

    Pokazuje się dopiero po pierwszym oknie (głównym albo awaryjnym), z tym oknem jako rodzicem.
    Przed pierwszym oknem byłoby jedynym oknem, a jego zamknięcie kończyłoby program.
    Okno-rodzic bywa niszczone przy przełączeniu firmy (`deleteLater`), a wraz z nim dziecko,
    czyli ostrzeżenie. Wtedy `shiboken6.isValid` mówi, że obiekt C++ zniknął, i ostrzeżenie
    powstaje od nowa przy nowym oknie. Sygnał `destroyed` odpada: PySide6 emituje go też przy
    sprzątaniu Pythona. Zamknięte przez użytkownika nie wraca. Komunikat jest niemodalny."""
    awaria = logowanie.awaria_zapisu_logu()
    if awaria is None or uchwyty.get("ostrzezenie_logu_zamkniete"):
        return
    ostrzezenie = uchwyty.get("ostrzezenie_logu")
    if isinstance(ostrzezenie, QMessageBox) and isValid(ostrzezenie):
        if ostrzezenie.parentWidget() is not okno:
            ostrzezenie.setParent(okno, ostrzezenie.windowFlags())
            ostrzezenie.show()
        return
    katalog, blad = awaria
    plik_logu = logowanie.plik_logu_programu()
    if plik_logu is None:
        opis_logu = "Program nie zapisuje pliku logu nigdzie, więc ślad awarii jest tylko w oknie błędu."
    else:
        opis_logu = f"Plik logu programu zapisuje się teraz w: {plik_logu}"
    ostrzezenie = QMessageBox(
        QMessageBox.Icon.Warning,
        "Brak prawa zapisu do danych programu",
        f"Program nie może zapisywać do katalogu {katalog}.\n\n"
        f"{opis_logu}\n\n"
        "Popraw uprawnienia do katalogu danych i uruchom program ponownie.\n\n"
        f"Szczegóły: {blad}",
        parent=okno,
    )
    ostrzezenie.setWindowModality(Qt.WindowModality.NonModal)
    ostrzezenie.finished.connect(lambda _wynik: uchwyty.__setitem__("ostrzezenie_logu_zamkniete", True))
    uchwyty["ostrzezenie_logu"] = ostrzezenie
    ostrzezenie.show()


def uruchom(argv: list[str] | None = None) -> int:
    sciezka_log = logowanie.skonfiguruj_logowanie()

    argv_pelne = argv if argv is not None else sys.argv
    sciezka_config = _wskazany_config(argv_pelne[1:])

    app = QApplication(argv_pelne)
    app.setOrganizationName(_ORGANIZACJA)
    app.setApplicationName(_APLIKACJA)
    # Czcionka i arkusz stylów PRZED zbudowaniem jakiegokolwiek okna (sekcja "Co
    # zbudować" pkt 2 zadania stylu) — inaczej pierwsze widżety
    # narysowałyby się domyślnym, bezstylowym wyglądem Qt.
    _wczytaj_czcionki()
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
        _pokaz_ekran_awaryjny(e, sciezka_log, uchwyty, _plik_po_bledzie(sciezka_config))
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
