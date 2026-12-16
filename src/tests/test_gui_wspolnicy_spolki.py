"""Ekran „Wspólnicy spółki cywilnej” w oknie: widzi go tylko spółka cywilna, a ekrany PIT-u
osoby fizycznej nie powstają przy spółce cywilnej (PIT płacą wspólnicy).

`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`. Podmiot powstaje procedurą
`uslugi.inicjacja.zaloz_podmiot`, tak jak w `test_gui_nawigacja_forma_prawna.py`.

Okno i jego testy idą tylko w Actions (`tests.yml`), lokalnie wystarczy `py_compile`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from pathlib import Path

from eliczydlo.core import config as core_config
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens.wspolnicy_spolki import _POL_DODAJ, EkranWspolnicySpolki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

NIP_SPOLKA_CYWILNA = "6312000059"
ROK = 2026


def _zaloz(katalog: Path, nip: str, nazwa: str, rejestr: Path, forma: str):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test wspólników", nip=nip),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=date(2026, 1, 1),
        sekrety_katalog=(katalog.parent / "sekrety").as_posix(),
        rejestr=rejestr,
        forma_prawna=forma,
    )


@pytest.fixture
def podmioty(tmp_path, _rejestr_podmiotow_pod_tmp):
    """JDG i spółka cywilna obok siebie, każda z własną bazą i `config.toml`."""
    (tmp_path / "sekrety").mkdir()
    jdg = _zaloz(tmp_path / "firma-jdg", NIP_TESTOWY, "Firma JDG", _rejestr_podmiotow_pod_tmp, "jdg")
    cywilna = _zaloz(
        tmp_path / "firma-cywilna", NIP_SPOLKA_CYWILNA, "Spółka cywilna", _rejestr_podmiotow_pod_tmp, "sp_cywilna"
    )
    return jdg, cywilna


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def test_okno_spolki_cywilnej_ma_ekran_wspolnikow_i_kpir(qtbot, podmioty, pomost_zadan):
    """Spółka cywilna dostaje swój ekran wspólników i KPiR (tę samą księgę co JDG)."""
    _jdg, cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, cywilna)
    try:
        assert okno._ekran_wspolnicy_spolki is not None
        assert isinstance(okno._ekran_wspolnicy_spolki, EkranWspolnicySpolki)
        assert "wspolnicy_spolki" in okno._numer_ekranu
        assert "ksiega" in okno._numer_ekranu
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_spolki_cywilnej_nie_buduje_ekranow_pit(qtbot, podmioty, pomost_zadan):
    """PIT osoby fizycznej należy do JDG. Przy spółce cywilnej ekran nie powstaje, więc
    nawigacja go nie pokazuje i nikt nie dojdzie do odmowy po kliknięciu."""
    _jdg, cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, cywilna)
    try:
        assert okno._ekran_podatki is None
        assert okno._ekran_ryczalt is None
        assert okno._ekran_podsumowanie_miesiaca is None
        assert okno._ekran_rozliczenie_roczne is None
        assert okno._ekran_pit11_danina is None
        assert okno._ekran_podatki_lokalne is None
        assert okno._ekran_profile_podatkowe is None
        assert okno._ekran_profile_ubezpieczeniowe is None
        for klucz in ("podatki", "ryczalt", "podsumowanie_miesiaca", "rozliczenie_roczne", "pit11_danina"):
            assert klucz not in okno._numer_ekranu, klucz
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_jdg_nie_ma_ekranu_wspolnikow(qtbot, podmioty, pomost_zadan):
    """Ekran wspólników jest tylko dla spółki cywilnej, a JDG ma swoje ekrany PIT-u."""
    jdg, _cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, jdg)
    try:
        assert okno._ekran_wspolnicy_spolki is None
        assert "wspolnicy_spolki" not in okno._numer_ekranu
        assert okno._ekran_podatki is not None
        assert "podatki" in okno._numer_ekranu
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dopisanie_wspolnika_z_ekranu_zapisuje_wiersz_i_pokazuje_liste(qtbot, podmioty, pomost_zadan):
    """Okno dopisuje wspólnika tą samą usługą co CLI: wiersz w bazie, a lista na ekranie
    odświeża się z bazy, nie z tego, co wpisano w polu."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._nazwa.setText("Anna Testowa")
        ekran._udzial.setText("1/2")
        ekran._forma.setCurrentIndex(ekran._forma.findData("liniowy"))
        # Pierwsza odpowiedź po starcie ekranu to odczyt listy, więc czekamy na odpowiedź na dopisanie.
        with qtbot.waitSignal(
            watek.wynik_gotowy,
            check_params_cb=lambda id_polecenia, _wynik: id_polecenia == _POL_DODAJ,
            timeout=5000,
        ):
            ekran._dodaj()
        qtbot.waitUntil(lambda: "Anna Testowa" in ekran._lista.toPlainText(), timeout=5000)
        assert "1/2" in ekran._lista.toPlainText()
        assert "liniowy" in ekran._lista.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()
