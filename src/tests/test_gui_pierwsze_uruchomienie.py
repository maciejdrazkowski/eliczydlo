"""Pierwsze uruchomienie okna bez configu: gdzie ląduje log i jakie drogi daje
ekran awaryjny.

Instalator ustawia zmienną `ELICZYDLO_CONFIG` na `config.toml` w katalogu
danych użytkownika, którego przy pierwszym starcie jeszcze nie ma. Start bez
configu ma zostawić wpis w `gui.log` obok tego miejsca (nie w katalogu
tymczasowym), a ekran awaryjny ma dać dwie drogi: wskazanie istniejącego
configu i założenie nowego podmiotu tą samą funkcją usługi, którą woła
`eliczydlo podmiot zaloz` (reguła 4: okno niczego nie liczy).

`uruchom()` woła tu prawdziwy kod, z podstawioną wyłącznie klasą
`QApplication` (proces testowy ma już jedną instancję z pytest-qt)."""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import InicjacjaError, KonfiguracjaError
from eliczydlo import __main__ as cli
from eliczydlo.core import config as core_config
from eliczydlo.gui import aplikacja, ekran_awaryjny, logowanie
from eliczydlo.gui.ekran_awaryjny import DialogNowegoPodmiotu, EkranAwaryjny
from eliczydlo.uslugi import inicjacja, rejestr_podmiotow

NIP_NOWY = "1132988888"
NAZWA = "Nowa Firma Jan Kowalski"
DATA = "2026-04-01"


@pytest.fixture(autouse=True)
def izolacja_logowania():
    """`logging` i `sys.excepthook` są globalne, a `uruchom()` zmienia oba."""
    hook = sys.excepthook
    root = logging.getLogger()
    przed = list(root.handlers)
    poziom = root.level
    yield
    sys.excepthook = hook
    for h in list(root.handlers):
        if h not in przed:
            root.removeHandler(h)
            h.close()
    root.setLevel(poziom)


@pytest.fixture
def rejestr(tmp_path, monkeypatch) -> Path:
    plik = tmp_path / "rejestr" / "podmioty.toml"
    monkeypatch.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(plik))
    return plik


class _FalszywaAplikacja:
    """Zamiast `QApplication`: ta sama powierzchnia, której używa `uruchom()`,
    a `exec()` wraca od razu (bez pętli zdarzeń)."""

    def __init__(self, argv) -> None:
        pass

    def setOrganizationName(self, nazwa: str) -> None:
        pass

    def setApplicationName(self, nazwa: str) -> None:
        pass

    def setStyleSheet(self, arkusz: str) -> None:
        pass

    def exec(self) -> int:
        return 0


def _wypelnij(dialog: DialogNowegoPodmiotu, *, forma="jdg", nip=NIP_NOWY, nazwa=NAZWA, data=DATA) -> None:
    dialog.forma.setCurrentIndex(max(dialog.forma.findData(forma), 0))
    dialog.nip.setText(nip)
    dialog.nazwa.setText(nazwa)
    dialog.data_rozpoczecia.setText(data)


# --------------------------------------------------------------------------
# Log przy braku configu
# --------------------------------------------------------------------------


def test_katalog_logow_idzie_za_zmienna_takze_gdy_pliku_jeszcze_nie_ma(tmp_path, monkeypatch):
    plik = tmp_path / "dane-uzytkownika" / "config.toml"
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik))

    assert not plik.exists()
    assert logowanie.znajdz_katalog_logow() == plik.parent / "dane" / "logi"


def test_start_bez_configu_zostawia_wpis_w_gui_log_w_katalogu_ze_zmiennej(
    qtbot, tmp_path, monkeypatch
):
    """Kryterium wprost: `uruchom()` bez configu pod ścieżką ze zmiennej."""
    plik = tmp_path / "dane-uzytkownika" / "config.toml"
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik))
    monkeypatch.setattr(aplikacja, "QApplication", _FalszywaAplikacja)

    kod = aplikacja.uruchom(["eliczydlo-okno"])

    assert kod == 0
    log = plik.parent / "dane" / "logi" / "gui.log"
    assert log.is_file()
    tresc = log.read_text(encoding="utf-8")
    assert "KonfiguracjaError" in tresc
    assert "CRITICAL" in tresc
    assert str(plik) in tresc


# --------------------------------------------------------------------------
# Dwie drogi na ekranie
# --------------------------------------------------------------------------


def test_brak_configu_daje_ekran_z_obiema_drogami(qtbot):
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)

    assert ekran.przycisk_wskaz.text().startswith("Wskaż istniejący config")
    assert ekran.przycisk_nowy.text().startswith("Załóż nowy podmiot")


def test_inna_awaria_startu_nie_pokazuje_drog_pierwszego_uruchomienia(qtbot):
    ekran = EkranAwaryjny(RuntimeError("cokolwiek"))
    qtbot.addWidget(ekran)

    assert not hasattr(ekran, "przycisk_wskaz")
    assert not hasattr(ekran, "przycisk_nowy")


def test_wskazanie_configu_emituje_wybrana_sciezke(qtbot, tmp_path, monkeypatch):
    wybrany = tmp_path / "gdzies" / "config.toml"
    monkeypatch.setattr(
        ekran_awaryjny.QFileDialog, "getOpenFileName", lambda *a, **k: (str(wybrany), "")
    )
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(ekran.config_wskazany, timeout=2000) as blok:
        ekran.przycisk_wskaz.click()

    assert blok.args == [wybrany]


def test_anulowanie_wyboru_configu_nic_nie_emituje(qtbot, monkeypatch):
    monkeypatch.setattr(ekran_awaryjny.QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)

    with qtbot.assertNotEmitted(ekran.config_wskazany):
        ekran.przycisk_wskaz.click()


# --------------------------------------------------------------------------
# Nowy podmiot: ta sama funkcja usługi co CLI
# --------------------------------------------------------------------------


def test_nowy_podmiot_woła_zaloz_podmiot_z_tymi_samymi_argumentami_co_cli(
    qtbot, tmp_path, monkeypatch
):
    """Podmiana w miejscu usługi: okno i CLI dostają ten sam zestaw argumentów.
    Różni się tylko koperta (źródło `gui` i `cli`); katalog sekretów zostaje
    na wspólnym domyślniku usługi (`sekrety`), którego okno nie nadpisuje."""
    wolania: list[tuple[tuple, dict]] = []

    def podstawiona(*args, **kwargs):
        wolania.append((args, kwargs))
        raise InicjacjaError("podstawione, nic nie powstaje")

    monkeypatch.setattr(inicjacja, "zaloz_podmiot", podstawiona)
    # Obie drogi wchodzą przez adapter `klienci.polecenia.zaloz_podmiot` (ta sama
    # funkcja dla okna i CLI); sprawdzamy to zapisem wywołań adaptera.
    from eliczydlo.klienci import polecenia as klienci_polecenia

    przez_adapter: list[str] = []
    oryginalny_adapter = klienci_polecenia.zaloz_podmiot

    def adapter_z_zapisem(*args, **kwargs):
        przez_adapter.append(kwargs["kontekst"].source)
        return oryginalny_adapter(*args, **kwargs)

    monkeypatch.setattr(klienci_polecenia, "zaloz_podmiot", adapter_z_zapisem)
    katalog = tmp_path / "nowy"

    cli._polecenie_podmiot_zaloz(
        argparse.Namespace(
            katalog=str(katalog),
            nip=NIP_NOWY,
            nazwa=NAZWA,
            data_rozpoczecia=DATA,
            forma="jdg",
            sekrety="sekrety",
        )
    )
    dialog = DialogNowegoPodmiotu(katalog)
    qtbot.addWidget(dialog)
    _wypelnij(dialog)
    dialog.zaloz()

    assert len(wolania) == 2
    assert sorted(przez_adapter) == ["cli", "gui"]
    (args_cli, kw_cli), (args_gui, kw_gui) = wolania
    assert args_cli == args_gui == (katalog,)
    assert kw_cli["kontekst"].source == "cli"
    assert kw_gui["kontekst"].source == "gui"
    assert kw_gui["kontekst"].entity_id == NIP_NOWY
    for kw in (kw_cli, kw_gui):
        kw.pop("kontekst")
    # Katalog sekretów niesie wspólny domyślnik: CLI przekazuje swój domyślnik `sekrety`, okno nic,
    # a adapter przekazuje domyślnik usługi. Oba wywołania mają więc tę samą wartość.
    assert kw_gui == kw_cli == {
        "nip": NIP_NOWY,
        "nazwa": NAZWA,
        "data_rozpoczecia": date(2026, 4, 1),
        "forma_prawna": "jdg",
        "sekrety_katalog": "sekrety",
    }
    assert dialog.wynik is None
    assert "podstawione" in dialog.komunikat.text()


def test_nowy_podmiot_zostawia_katalog_config_baze_i_slad_w_dzienniku(
    qtbot, tmp_path, rejestr
):
    katalog = tmp_path / "dane-uzytkownika"
    dialog = DialogNowegoPodmiotu(katalog)
    qtbot.addWidget(dialog)
    _wypelnij(dialog)

    dialog.zaloz()

    assert dialog.wynik is not None
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert (katalog / "config.toml").is_file()
    baza = katalog / "dane" / "eliczydlo.db"
    assert baza.is_file()
    conn = sqlite3.connect(baza)
    try:
        (zrodlo,) = conn.execute(
            "SELECT source FROM dziennik_zdarzen WHERE operacja = 'podmiot.zalozony'"
        ).fetchone()
    finally:
        conn.close()
    assert zrodlo == "gui"
    (wpis,) = rejestr_podmiotow.wczytaj(rejestr)
    assert wpis.entity_id == NIP_NOWY


def test_zalozenie_po_starcie_bez_configu_nie_jest_blokowane_logiem(
    qtbot, tmp_path, monkeypatch, rejestr
):
    """Prawdziwa kolejność: start bez configu zakłada `dane/logi`, a dopiero
    potem użytkownik zakłada podmiot w tym samym katalogu."""
    plik = tmp_path / "dane-uzytkownika" / "config.toml"
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik))
    monkeypatch.setattr(aplikacja, "QApplication", _FalszywaAplikacja)
    aplikacja.uruchom(["eliczydlo-okno"])
    assert (plik.parent / "dane" / "logi" / "gui.log").is_file()

    dialog = DialogNowegoPodmiotu(plik.parent)
    qtbot.addWidget(dialog)
    _wypelnij(dialog)
    dialog.zaloz()

    assert dialog.wynik is not None, dialog.komunikat.text()
    assert core_config.wczytaj(sciezka_config=plik).firma_nip == NIP_NOWY


@pytest.mark.parametrize(
    ("pola", "fragment"),
    [
        ({"forma": None}, "Forma prawna podmiotu nie została podana"),
        ({"nip": "123"}, "nie ma dziesięciu cyfr"),
        ({"nazwa": "  "}, "Nazwa podmiotu jest pusta"),
        ({"data": "01.04.2026"}, "RRRR-MM-DD"),
        ({"data": ""}, "RRRR-MM-DD"),
    ],
)
def test_odmowa_zostaje_w_oknie_i_nic_nie_powstaje(qtbot, tmp_path, rejestr, pola, fragment):
    katalog = tmp_path / "dane-uzytkownika"
    dialog = DialogNowegoPodmiotu(katalog)
    qtbot.addWidget(dialog)
    _wypelnij(dialog, **pola)

    dialog.zaloz()

    assert dialog.wynik is None
    assert fragment in dialog.komunikat.text()
    assert not katalog.exists()
    assert not rejestr.exists()


def test_niepusty_katalog_jest_odmowa_z_komunikatem_uslugi(qtbot, tmp_path, rejestr):
    katalog = tmp_path / "dane-uzytkownika"
    (katalog / "dane" / "eksport").mkdir(parents=True)
    dialog = DialogNowegoPodmiotu(katalog)
    qtbot.addWidget(dialog)
    _wypelnij(dialog)

    dialog.zaloz()

    assert dialog.wynik is None
    assert "nie jest pusty" in dialog.komunikat.text()
    assert not (katalog / "config.toml").exists()


def test_przycisk_nowego_podmiotu_pokazuje_czynnosci_wlasciciela_i_oddaje_config(
    qtbot, tmp_path, monkeypatch, rejestr
):
    """Całość na ekranie: katalog z zmiennej, formularz, wynik z listą
    czynności, przycisk uruchomienia emituje założony config."""
    plik = tmp_path / "dane-uzytkownika" / "config.toml"
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik))

    def wypelnij_i_zaloz(dialog: DialogNowegoPodmiotu) -> QDialog.DialogCode:
        assert dialog.katalog == plik.parent
        _wypelnij(dialog)
        dialog.zaloz()
        return dialog.result()

    monkeypatch.setattr(DialogNowegoPodmiotu, "exec", wypelnij_i_zaloz)
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)
    ekran.show()

    ekran.przycisk_nowy.click()

    tekst = ekran.wynik_zalozenia.toPlainText()
    assert ekran.wynik_zalozenia.isVisible()
    assert NIP_NOWY in tekst
    assert "CZYNNOŚCI, KTÓRYCH PROGRAM NIE WYKONA ZA CIEBIE" in tekst
    assert "POLA DO UZUPEŁNIENIA" in tekst
    assert not ekran.przycisk_nowy.isEnabled()
    with qtbot.waitSignal(ekran.config_wskazany, timeout=2000) as blok:
        ekran.przycisk_uruchom.click()
    assert blok.args == [plik]


def test_nowy_podmiot_bez_zmiennej_pyta_o_katalog(qtbot, tmp_path, monkeypatch, rejestr):
    monkeypatch.delenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, raising=False)
    wybrany = tmp_path / "wybrany"
    monkeypatch.setattr(
        ekran_awaryjny.QFileDialog, "getExistingDirectory", lambda *a, **k: str(wybrany)
    )
    katalogi: list[Path] = []

    def zapamietaj(dialog: DialogNowegoPodmiotu) -> QDialog.DialogCode:
        katalogi.append(dialog.katalog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(DialogNowegoPodmiotu, "exec", zapamietaj)
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)

    ekran.przycisk_nowy.click()

    assert katalogi == [wybrany]
    assert not ekran.wynik_zalozenia.isVisible()


# --------------------------------------------------------------------------
# Powrót do startu z configiem z ekranu
# --------------------------------------------------------------------------


def _config_na_dysku(tmp_path: Path, rejestr: Path) -> Path:
    from eliczydlo.core.kontekst import Kontekst

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "podmiot",
        kontekst=Kontekst.nowy(entity_id=NIP_NOWY, source="test", reason="test"),
        nip=NIP_NOWY,
        nazwa=NAZWA,
        data_rozpoczecia=date(2026, 4, 1),
        rejestr=rejestr,
        forma_prawna="jdg",
    )
    return wynik.plik_config


def test_wskazany_config_chowa_ekran_i_startuje_okno(qtbot, tmp_path, rejestr, monkeypatch):
    plik = _config_na_dysku(tmp_path, rejestr)
    start: list[object] = []
    monkeypatch.setattr(aplikacja, "_wystartuj", lambda cfg, log, uchwyty: start.append(cfg))
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)
    ekran.show()

    aplikacja._start_z_wskazanego_configu(ekran, plik, tmp_path / "gui.log", {})

    assert len(start) == 1
    assert start[0].firma_nip == NIP_NOWY  # type: ignore[attr-defined]
    assert not ekran.isVisible()


def test_zly_wskazany_config_zostaje_na_ekranie_i_w_logu(qtbot, tmp_path, monkeypatch):
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")
    start: list[object] = []
    monkeypatch.setattr(aplikacja, "_wystartuj", lambda cfg, log, uchwyty: start.append(cfg))
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)
    ekran.show()
    nie_ma = tmp_path / "nie-ma" / "config.toml"

    aplikacja._start_z_wskazanego_configu(ekran, nie_ma, sciezka_log, {})

    assert start == []
    assert ekran.isVisible()
    assert str(nie_ma) in ekran.komunikat.text()
    assert str(nie_ma) in sciezka_log.read_text(encoding="utf-8")


def test_ekran_awaryjny_ze_startu_zwraca_config_do_startu_okna(qtbot, tmp_path, monkeypatch):
    """Połączenie sygnału ekranu z ponownym startem robi `_pokaz_ekran_awaryjny`,
    jedyna droga, którą ekran trafia na ekran przy braku configu."""
    sciezka_log = logowanie.skonfiguruj_logowanie(tmp_path / "logi")
    wolania: list[tuple[object, Path]] = []
    monkeypatch.setattr(
        aplikacja,
        "_start_z_wskazanego_configu",
        lambda ekran, sciezka, log, uchwyty: wolania.append((ekran, sciezka)),
    )
    uchwyty: dict[str, object] = {}

    aplikacja._pokaz_ekran_awaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"), sciezka_log, uchwyty)

    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)  # type: ignore[arg-type]
    assert ekran.isVisible()  # type: ignore[attr-defined]
    ekran.config_wskazany.emit(tmp_path / "x" / "config.toml")  # type: ignore[attr-defined]
    assert wolania == [(ekran, tmp_path / "x" / "config.toml")]


def test_formularz_podmiotu_oferuje_wszystkie_formy_z_configu(qtbot, tmp_path):
    """Pozycje formularza idą z `FORMY_PRAWNE`. Bez spółki cywilnej wspólnik
    zakładał podmiot jako JDG albo sp. z o.o., bo innej formy w oknie nie było."""
    dialog = DialogNowegoPodmiotu(tmp_path / "nowy")
    qtbot.addWidget(dialog)

    formy = [dialog.forma.itemData(i) for i in range(dialog.forma.count())]
    assert formy[1:] == list(core_config.FORMY_PRAWNE) == ["jdg", "sp_zoo", "sp_cywilna"]


def test_formularz_zaklada_spolke_cywilna(qtbot, tmp_path, rejestr):
    dialog = DialogNowegoPodmiotu(tmp_path / "dane-uzytkownika")
    qtbot.addWidget(dialog)
    _wypelnij(dialog, forma="sp_cywilna")

    dialog.zaloz()

    assert dialog.wynik is not None
    assert dialog.wynik.forma_prawna == "sp_cywilna"


def test_blad_zapisu_zostaje_w_formularzu_zamiast_zabic_okna(qtbot, tmp_path, rejestr, monkeypatch):
    """Błąd systemu plików (np. brak miejsca) to odmowa do pokazania w oknie, nie
    wyjątek wychodzący z przycisku „Załóż”."""

    def padnij(*args, **kwargs):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(ekran_awaryjny.klienci_polecenia, "zaloz_podmiot", padnij)
    dialog = DialogNowegoPodmiotu(tmp_path / "dane-uzytkownika")
    qtbot.addWidget(dialog)
    _wypelnij(dialog)

    dialog.zaloz()

    assert dialog.wynik is None
    assert "brak miejsca na dysku" in dialog.komunikat.text()


def test_zmienna_na_plik_o_innej_nazwie_niz_config_toml_nie_wyznacza_katalogu(
    qtbot, tmp_path, monkeypatch, rejestr
):
    """`zaloz_podmiot` pisze `config.toml`; zmienna na inną nazwę wskazałaby
    przy następnym starcie plik, którego założenie nie tworzy."""
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(tmp_path / "gdzies" / "inny.toml"))
    wybrany = tmp_path / "wybrany"
    monkeypatch.setattr(
        ekran_awaryjny.QFileDialog, "getExistingDirectory", lambda *a, **k: str(wybrany)
    )
    katalogi: list[Path] = []

    def zapamietaj(dialog: DialogNowegoPodmiotu) -> QDialog.DialogCode:
        katalogi.append(dialog.katalog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(DialogNowegoPodmiotu, "exec", zapamietaj)
    ekran = EkranAwaryjny(KonfiguracjaError("brak configu", kod="konfiguracja.brak_pliku"))
    qtbot.addWidget(ekran)

    ekran.przycisk_nowy.click()

    assert katalogi == [wybrany]


def test_uruchom_przekazuje_config_z_flagi_a_nie_zmienna_srodowiskowa(tmp_path, monkeypatch):
    """`uruchom(argv)` z `--config` ma wczytać firmę ze wskazanego pliku.

    Zmienna `ELICZYDLO_CONFIG` wskazuje INNĄ firmę (NIP 2222222222). Gdyby
    `uruchom` wołało `core_config.wczytaj()` bez `sciezka_config`, okno
    otworzyłoby bazę tej drugiej firmy, a testy składające `_wskazany_config`
    ręcznie by tego nie zauważyły. Test woła `uruchom` naprawdę, z atrapą
    `QApplication` i rejestratorem zamiast `_wystartuj`."""
    plik_flaga = tmp_path / "flaga" / "config.toml"
    plik_env = tmp_path / "env" / "config.toml"
    for plik, nip in ((plik_flaga, "1111111111"), (plik_env, "2222222222")):
        plik.parent.mkdir(parents=True)
        plik.write_text(
            "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
            f'[firma]\nnazwa = "Testowa Firma"\nnip = "{nip}"\n\n'
            '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\n\n'
            "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n\n"
            '[sciezki]\neksport = "eksport"\nbaza_danych = "baza.db"\n\n'
            "[podatki]\n\n[jpk]\n",
            encoding="utf-8",
        )
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik_env))
    monkeypatch.setattr(aplikacja, "QApplication", _FalszywaAplikacja)
    wystartowane = []
    monkeypatch.setattr(
        aplikacja,
        "_wystartuj",
        lambda cfg, sciezka_log, uchwyty: wystartowane.append(cfg),
    )

    kod = aplikacja.uruchom(["eliczydlo-okno", "--config", str(plik_flaga)])

    assert kod == 0
    (cfg,) = wystartowane
    assert cfg.firma_nip == "1111111111"
    assert cfg.katalog_glowny == plik_flaga.parent
