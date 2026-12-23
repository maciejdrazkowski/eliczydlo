"""`aplikacja._zaloguj_i_zbuduj_ekran_awaryjny`
(start przez `pythonw` na uszkodzonej bazie): ekran
awaryjny pokazywał się poprawnie, ale start złapany przez
`WatekBazy.blad_startu` (albo przez `bledy.KonfiguracjaError`
przed startem wątku) omija `sys.excepthook`, więc bez jawnego logowania
tutaj `gui.log` zostawał pusty mimo realnej awarii startu — użytkownik
widziałby okno, ale ścieżka do logu w nim wskazywałaby na plik bez
śladu. Ten test sprawdza dokładnie tę ścieżkę, niezależnie od testów
`test_gui_logowanie.py` (które sprawdzają `sys.excepthook`, czyli inną
ścieżkę).

Druga część pliku (od `_wskazany_config`) testuje / `--config`
dla okna, symetrycznie do CLI. `uruchom` samo NIE jest tu wołane —
konstruuje `QApplication`, a proces testowy ma już jedną instancję z
`qapp`/`qtbot` (pytest-qt), więc druga rzuca `RuntimeError` (zmierzone).
Testy niżej wołają więc DOKŁADNIE te same dwa kroki co `uruchom`
(`_wskazany_config` -> `core_config.wczytaj(sciezka_config=...)` ->
w razie sukcesu `WatekBazy`, w razie `KonfiguracjaError` ekran
awaryjny), pomijając wyłącznie budowę okna Qt."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import logging
from datetime import date
from pathlib import Path

import pytest

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget
from shiboken6 import isValid

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.gui import aplikacja, logowanie
from eliczydlo.gui.aplikacja import (
    _plik_po_bledzie,
    _pokaz_okno_glowne,
    _pokaz_ostrzezenie_logu,
    _start_z_wskazanego_configu,
    _wskazany_config,
    _zaloguj_i_zbuduj_ekran_awaryjny,
)
from eliczydlo.gui.ekran_awaryjny import EkranAwaryjny
from eliczydlo.gui.watek_bazy import WatekBazy


@pytest.fixture
def logger_wyczyszczony():
    """Patrz `test_gui_logowanie.py::logger_wyczyszczony` — ten sam
    powód: `logging` jest globalny, handlery dodane w teście nie mogą
    przeciekać do reszty suite'u."""
    root = logging.getLogger()
    handlery_przed = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in handlery_przed:
            root.removeHandler(h)
            h.close()


def test_blad_startu_trafia_do_pliku_log(qtbot, tmp_path, logger_wyczyszczony):
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")

    try:
        raise RuntimeError("baza uszkodzona — test awarii startu")
    except RuntimeError as e:
        ekran = _zaloguj_i_zbuduj_ekran_awaryjny(e, sciezka_log)
    qtbot.addWidget(ekran)

    tresc = sciezka_log.read_text(encoding="utf-8")
    assert "baza uszkodzona — test awarii startu" in tresc
    assert "RuntimeError" in tresc
    assert "CRITICAL" in tresc


def test_blad_startu_zwraca_ekran_awaryjny_z_poprawnym_tytulem(qtbot, tmp_path, logger_wyczyszczony):
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")

    ekran = _zaloguj_i_zbuduj_ekran_awaryjny(RuntimeError("cokolwiek"), sciezka_log)
    qtbot.addWidget(ekran)

    assert "niedostępna" in ekran.windowTitle().lower()


def _zapisz_config(katalog: Path, nip: str, *, plik_bazy: str = "baza.db") -> Path:
    """Config.toml minimalny, ale kompletny dla `WatekBazy.run`
    (`db.zapewnij_baze_nie_zniknela` czyta `[sciezki] eksport`,
    `uslugi.podmiot.zapewnij_podmiot` czyta `[firma] nip`/`nazwa`) — ten
    sam zestaw pól co `Konfiguracja` budowana wprost w
    `test_gui_ekran_awaryjny.py::_cfg`, tu zapisany na dysk, bo to
    właśnie plik na dysku ma wskazać `--config`."""
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnazwa = "Testowa Firma"\nnip = "{nip}"\n\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\n\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n\n"
        f'[sciezki]\neksport = "eksport"\nbaza_danych = "{plik_bazy}"\n\n'
        "[podatki]\n\n[jpk]\n",
        encoding="utf-8",
    )
    return plik


def test_wskazany_config_wyciaga_sciezke_z_flagi(tmp_path):
    plik = tmp_path / "config.toml"
    plik.write_text("[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = 'schtasks'\n\n[firma]\n", encoding="utf-8")

    wynik = _wskazany_config(["--config", str(plik)])

    assert wynik == plik


def test_wskazany_config_brak_flagi_zwraca_none():
    assert _wskazany_config([]) is None


def test_wskazany_config_ignoruje_nieznane_flagi_qt(tmp_path):
    # `argv` okna niesie też flagi samego Qt (np. `-style Fusion`) —
    # `parse_known_args` ma je przepuścić, nie odrzucić błędem
    # `unrecognized arguments`.
    plik = tmp_path / "config.toml"
    plik.write_text("[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = 'schtasks'\n\n[firma]\n", encoding="utf-8")

    wynik = _wskazany_config(["-style", "Fusion", "--config", str(plik), "-platform", "windows"])

    assert wynik == plik


def test_config_z_flagi_ma_pierwszenstwo_nad_zmienna_srodowiskowa(tmp_path, monkeypatch):
    """Dokładnie ta sama kompozycja co w `uruchom`: `_wskazany_config`
    wynik idzie wprost do `core_config.wczytaj(sciezka_config=...)`,
    gdzie `sciezka_config` ma pierwszeństwo przed `ELICZYDLO_CONFIG`
    (`core/config.py::wczytaj`, punkt 1 kolejności) — ten sam wybór,
    który CLI robi przez `args.config`."""
    plik_flaga = _zapisz_config(tmp_path / "flaga", "1111111111")
    plik_env = _zapisz_config(tmp_path / "env", "2222222222")
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik_env))

    sciezka_config = _wskazany_config(["--config", str(plik_flaga)])
    cfg = core_config.wczytaj(sciezka_config=sciezka_config)

    assert cfg.firma_nip == "1111111111"
    assert cfg.katalog_glowny == plik_flaga.parent


def test_brak_flagi_config_spada_do_zmiennej_srodowiskowej(tmp_path, monkeypatch):
    """Symetria z CLI: bez `--config` okno ma dziś JEDYNĄ drogę do drugiej
    bazy przez `ELICZYDLO_CONFIG` — to dalej działa po
    tylko teraz `--config` jest alternatywą, nie jedyną drogą."""
    plik_env = _zapisz_config(tmp_path / "env", "3333333333")
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik_env))

    sciezka_config = _wskazany_config([])
    cfg = core_config.wczytaj(sciezka_config=sciezka_config)

    assert cfg.firma_nip == "3333333333"


def test_config_nieistniejacy_konczy_sie_odmowa_i_ekranem_awaryjnym(
    qtbot, tmp_path, logger_wyczyszczony
):
    """Ta sama para wywołań co w `uruchom` (parsowanie -> `wczytaj` ->
    `except KonfiguracjaError` -> ekran awaryjny) — program
    ma ODMÓWIĆ z instrukcją, nigdy wystartować z wartością zastępczą."""
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")
    sciezka_config = _wskazany_config(["--config", str(tmp_path / "nie-ma-takiego-pliku.toml")])

    with pytest.raises(KonfiguracjaError, match="--config"):
        core_config.wczytaj(sciezka_config=sciezka_config)

    try:
        core_config.wczytaj(sciezka_config=sciezka_config)
    except KonfiguracjaError as e:
        ekran = _zaloguj_i_zbuduj_ekran_awaryjny(e, sciezka_log)
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Brak ustawień programu"
    tresc = sciezka_log.read_text(encoding="utf-8")
    assert "--config wskazuje na nieistniejący plik" in tresc


def test_config_wskazany_flaga_otwiera_watek_bazy_na_tmp_path(qtbot, tmp_path):
    """"okno z `--config` na bazie z `tmp_path`" — dowód, że kompozycja
    `_wskazany_config` + `core_config.wczytaj` daje `Konfiguracja`, na
    której `WatekBazy` (dokładnie to, co `uruchom` buduje po
    `wczytaj`) otwiera i migruje bazę pod wskazanym katalogiem, nie
    pod prawdziwym repo."""
    plik_config = _zapisz_config(tmp_path / "podmiot-b", "4444444444")

    sciezka_config = _wskazany_config(["--config", str(plik_config)])
    cfg = core_config.wczytaj(sciezka_config=sciezka_config)
    assert cfg.katalog_glowny == plik_config.parent

    sciezka_bazy = cfg.sciezka("baza_danych")
    assert sciezka_bazy == plik_config.parent / "baza.db"

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    watek.zatrzymaj()
    watek.wait()

    assert sciezka_bazy.is_file()


def test_pokazanie_okna_glownego_zostawia_wpis_w_logu(tmp_path, logger_wyczyszczony):
    """Test dymny instalatora sprawdza wpis w gui.log, a nie sam żywy proces.
    Bez wpisu proces bez okna wyglądałby tak samo jak okno."""
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")
    pokazane: list[bool] = []

    class _Okno:
        def show(self) -> None:
            pokazane.append(True)

    _pokaz_okno_glowne(_Okno())

    assert pokazane == [True]
    tresc = sciezka_log.read_text(encoding="utf-8")
    assert "INFO" in tresc
    assert "Okno główne pokazane." in tresc


class _WatekOdmawiajacy(QObject):
    """Wątek, który od razu odmawia startu: te same sygnały co `WatekBazy`, bez bazy i bez wątku."""

    gotowy = Signal()
    blad_startu = Signal(object)

    def __init__(self, wyjatek: BaseException) -> None:
        super().__init__()
        self._wyjatek = wyjatek

    def start(self) -> None:
        self.blad_startu.emit(self._wyjatek)


def test_plik_wskazany_przyciskiem_trafia_na_ekran_bledu_configu(qtbot, tmp_path, monkeypatch):
    """Config wskazany na ekranie wczytuje się poprawnie, ale start odmawia (brak `[baza]`).
    Ekran „Błąd w config.toml” ma podać ten wskazany plik w szczegółach."""
    wskazany = tmp_path / "wskazany" / "config.toml"
    wskazany.parent.mkdir()
    wskazany.write_text(
        '[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n', encoding="utf-8"
    )
    odmowa = KonfiguracjaError(
        "config.toml nie ma klucza [baza] migracja_przy_starcie.", kod="konfiguracja.sesji"
    )
    monkeypatch.setattr(aplikacja, "utworz_watek", lambda cfg, entity_id=None: _WatekOdmawiajacy(odmowa))
    uchwyty: dict[str, object] = {}
    pierwszy = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(pierwszy)

    _start_z_wskazanego_configu(pierwszy, wskazany, None, uchwyty)

    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    assert ekran is not pierwszy
    assert ekran.windowTitle() == "Błąd w config.toml"
    opis = "\n".join(etykieta.text() for etykieta in ekran.findChildren(QLabel) if etykieta.property("rola") == "pusty-stan-opis")
    assert f"Plik: {wskazany}" in opis
    assert "Szczegóły: config.toml nie ma klucza [baza] migracja_przy_starcie." in opis


def test_blad_ustawien_przy_budowie_okna_daje_ekran_z_plikiem_configu(qtbot, tmp_path, monkeypatch):
    """Brak `[dzialalnosc] data_rozpoczecia` wychodzi dopiero przy budowie okna (`zbuduj_okno`), po otwarciu bazy.
    To odmowa configu, więc ekran „Błąd w config.toml” z plikiem, a nie „Nieoczekiwany błąd”.
    Inny wyjątek z budowy okna zostaje tam, gdzie był (nie jest mylony z odmową configu)."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnip = "1122003017"\n[sciezki]\nbaza_danych = "dane/k.db"\n', encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik)
    odmowa = KonfiguracjaError("brak data_rozpoczecia", kod="konfiguracja.data_rozpoczecia")

    class _PrzelacznikZOdmowa(QObject):
        okno_zbudowane = Signal(object)
        przelaczenie_nieudane = Signal(object)

        def __init__(self, cfg_, watek_):
            super().__init__()
            self.cfg = cfg_
            self.watek = watek_
            self.okno = None

        def zbuduj_okno(self):
            raise odmowa

    class _WatekGotowy(QObject):
        gotowy = Signal()
        blad_startu = Signal(object)

        def __init__(self):
            super().__init__()
            self.zatrzymany = False

        def start(self):
            self.gotowy.emit()

        def zatrzymaj(self):
            self.zatrzymany = True

        def wait(self):
            pass

    watki: list[_WatekGotowy] = []

    def nowy_watek(*_a, **_k):
        watek = _WatekGotowy()
        watki.append(watek)
        return watek

    monkeypatch.setattr(aplikacja, "utworz_watek", nowy_watek)
    monkeypatch.setattr(aplikacja, "PrzelacznikPodmiotu", _PrzelacznikZOdmowa)
    uchwyty: dict[str, object] = {}

    aplikacja._wystartuj(cfg, None, uchwyty)

    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    assert ekran.windowTitle() == "Błąd w config.toml"
    opis = "\n".join(etykieta.text() for etykieta in ekran.findChildren(QLabel) if etykieta.property("rola") == "pusty-stan-opis")
    assert f"Plik: {plik}" in opis
    assert len(watki) == 1
    assert watki[0].zatrzymany, "wątek startowy z odmową ustawień musi zostać zatrzymany przed ekranem"


def test_plik_po_bledzie_wskazuje_plik_ktory_odmowil(tmp_path):
    plik = tmp_path / "config.toml"
    plik.write_text("", encoding="utf-8")

    assert _plik_po_bledzie(plik) == plik
    assert _plik_po_bledzie(tmp_path / "nie-ma.toml") is None


def _awaria_zapisu_logu(monkeypatch, katalog: Path) -> None:
    """Symuluje brak prawa zapisu przez stan, który `skonfiguruj_logowanie` zapisuje po odmowie."""
    monkeypatch.setattr(logowanie, "_awaria_zapisu", (katalog, PermissionError(13, "Brak prawa zapisu")))


def test_ostrzezenie_o_zapisie_pojawia_sie_po_pierwszym_oknie_z_rodzicem(qtbot, tmp_path, monkeypatch):
    """Przed pierwszym oknem ostrzeżenia nie ma. Po ekranie awaryjnym jest: niemodalne, widoczne,
    z tym ekranem jako rodzicem, żeby jego zamknięcie nie kończyło programu jako ostatniego okna."""
    katalog = tmp_path / "dane" / "logi"
    _awaria_zapisu_logu(monkeypatch, katalog)
    uchwyty: dict[str, object] = {}
    assert "ostrzezenie_logu" not in uchwyty

    aplikacja._pokaz_ekran_awaryjny(
        KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"), tmp_path / "gui.log", uchwyty
    )

    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    ostrzezenie = uchwyty["ostrzezenie_logu"]
    qtbot.addWidget(ostrzezenie)
    assert ostrzezenie.parentWidget() is ekran
    assert ostrzezenie.isVisible()
    assert ostrzezenie.windowTitle() == "Brak prawa zapisu do danych programu"
    assert str(katalog) in ostrzezenie.text()
    assert ostrzezenie.windowModality() == Qt.WindowModality.NonModal


def test_ostrzezenie_idzie_za_oknem_glownym_gdy_ekran_sie_schowal(qtbot, tmp_path, monkeypatch):
    """Ekran awaryjny chowa się, gdy config podany na ekranie działa. Ostrzeżenie ma wtedy iść
    za oknem głównym, jako to samo jedno ostrzeżenie, a nie drugie."""
    _awaria_zapisu_logu(monkeypatch, tmp_path / "dane" / "logi")
    uchwyty: dict[str, object] = {}
    aplikacja._pokaz_ekran_awaryjny(
        KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"), tmp_path / "gui.log", uchwyty
    )
    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    ostrzezenie = uchwyty["ostrzezenie_logu"]
    qtbot.addWidget(ostrzezenie)
    ekran.hide()

    okno = QWidget()
    qtbot.addWidget(okno)
    okno.show()
    aplikacja._pokaz_ostrzezenie_logu(okno, uchwyty)

    assert uchwyty["ostrzezenie_logu"] is ostrzezenie
    assert ostrzezenie.parentWidget() is okno
    assert ostrzezenie.isVisible()


def test_ostrzezenie_zamkniete_przez_uzytkownika_nie_wraca(qtbot, tmp_path, monkeypatch):
    """Zamknięcie ostrzeżenia przyciskiem zostaje zamknięciem: kolejne okno go nie pokazuje."""
    _awaria_zapisu_logu(monkeypatch, tmp_path / "dane" / "logi")
    uchwyty: dict[str, object] = {}
    aplikacja._pokaz_ekran_awaryjny(
        KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"), tmp_path / "gui.log", uchwyty
    )
    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    ostrzezenie = uchwyty["ostrzezenie_logu"]
    qtbot.addWidget(ostrzezenie)
    ostrzezenie.done(0)
    assert uchwyty["ostrzezenie_logu_zamkniete"] is True
    ekran.hide()

    okno = QWidget()
    qtbot.addWidget(okno)
    okno.show()
    aplikacja._pokaz_ostrzezenie_logu(okno, uchwyty)

    assert not ostrzezenie.isVisible()


def test_ostrzezenie_po_usunieciu_starego_okna_powstaje_na_nowym(qtbot, tmp_path, monkeypatch):
    """Przy przełączeniu firmy stare okno idzie przez `deleteLater`, a z nim jego dziecko, czyli ostrzeżenie.
    Wtedy stary obiekt Qt znika naprawdę (`shiboken6.isValid` mówi `False`), a nowe okno dostaje świeże ostrzeżenie
    z nowym rodzicem. Stary obiekt nie może zostać w `uchwyty` jako martwy, bo wtedy `setParent` rzuca RuntimeError."""
    _awaria_zapisu_logu(monkeypatch, tmp_path / "dane" / "logi")
    uchwyty: dict[str, object] = {}

    stare = QWidget()
    qtbot.addWidget(stare)
    stare.show()
    aplikacja._pokaz_ostrzezenie_logu(stare, uchwyty)
    stare_ostrzezenie = uchwyty["ostrzezenie_logu"]
    assert stare_ostrzezenie.parentWidget() is stare

    stare.close()
    stare.deleteLater()
    QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()
    assert not isValid(stare)
    assert not isValid(stare_ostrzezenie)

    nowe = QWidget()
    qtbot.addWidget(nowe)
    nowe.show()
    aplikacja._pokaz_ostrzezenie_logu(nowe, uchwyty)

    nowe_ostrzezenie = uchwyty["ostrzezenie_logu"]
    qtbot.addWidget(nowe_ostrzezenie)
    assert nowe_ostrzezenie is not stare_ostrzezenie
    assert isValid(nowe_ostrzezenie)
    assert nowe_ostrzezenie.parentWidget() is nowe
    assert nowe_ostrzezenie.isVisible()


def test_zamkniecie_ostrzezenia_nie_konczy_programu(qtbot, tmp_path, monkeypatch):
    """Zamknięcie ostrzeżenia nie może być ostatnim zamknięciem: kończenie programu przy ostatnim oknie zostaje
    włączone, a ostrzeżenie zamknięte nie wyzwala `quit`. Okno główne zostaje żywe i widoczne."""
    _awaria_zapisu_logu(monkeypatch, tmp_path / "dane" / "logi")
    uchwyty: dict[str, object] = {}
    okno = QWidget()
    qtbot.addWidget(okno)
    okno.show()
    aplikacja._pokaz_ostrzezenie_logu(okno, uchwyty)
    ostrzezenie = uchwyty["ostrzezenie_logu"]

    ostrzezenie.done(0)

    assert QApplication.quitOnLastWindowClosed() is True
    assert isValid(okno)
    assert okno.isVisible()
    assert not ostrzezenie.isVisible()
    assert uchwyty["ostrzezenie_logu_zamkniete"] is True
