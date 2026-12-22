"""Okno główne mieści się na zwykłym ekranie, a każdy jego ekran w stosie ekranów.

`QStackedWidget` bierze minimalny rozmiar z największej strony, więc jeden długi napis bez zawijania na jednym ekranie
rozpycha całe okno. Tak okno miało kiedyś minimum 7942 x 2357 px i nie dało się go zmniejszyć do rozmiaru monitora.
Test buduje prawdziwe okno firmy jednoosobowej i spółki, a przy porażce wymienia wszystkie za duże ekrany i napisy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QScrollArea, QWidget

from eliczydlo.core import config as core_config
from eliczydlo.gui import styl
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy

#: Miejsce na ekran w oknie 1180 x 820 px: 1180 - 252 px nawigacji i 820 px bez paska górnego, paska środowiska i stopki
#: (te same liczby co w `test_gui_budzet_1180.py`).
SZEROKOSC_EKRANU = 928
WYSOKOSC_EKRANU = 681


@pytest.fixture
def arkusz(qapp):
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _opis(widget: QWidget) -> str:
    tekst = getattr(widget, "text", None)
    napis = tekst() if callable(tekst) else ""
    return f"{type(widget).__name__} {widget.objectName()!r} {str(napis)[:70]!r}"


def _za_szerokie(korzen: QWidget) -> list[str]:
    """Najgłębsze widżety, których minimum przekracza szerokość ekranu: przyczyna, a nie każdy jej rodzic."""
    winne = []
    for widget in korzen.findChildren(QWidget):
        if widget.isHidden() or widget.minimumSizeHint().width() <= SZEROKOSC_EKRANU:
            continue
        if not any(
            not d.isHidden() and d.minimumSizeHint().width() > SZEROKOSC_EKRANU for d in widget.findChildren(QWidget)
        ):
            winne.append(f"    {widget.minimumSizeHint().width()} px: {_opis(widget)}")
    return winne


@pytest.mark.parametrize("forma", ["jdg", "spolka"])
def test_kazdy_ekran_miesci_sie_w_oknie(forma, qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, arkusz):
    podmiot = getattr(dwa_podmioty_jdg_i_spolka, forma)
    cfg = core_config.wczytaj(sciezka_config=podmiot.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        okno = OknoGlowne(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
        qtbot.addWidget(okno)
        okno.resize(1180, 820)
        okno.show()
        qtbot.waitExposed(okno)
        qtbot.wait(500)

        za_duze = []
        uciete = []
        for klucz, numer in okno._numer_ekranu.items():
            ekran = okno._stos_ekranow.widget(numer)
            minimum = ekran.minimumSizeHint().expandedTo(ekran.minimumSize())
            # Treść w przewijaniu nie rozpycha okna, ale szersza od ekranu wymaga przewijania w bok przy czytaniu.
            tresci = [
                obszar.widget().minimumSizeHint().width()
                for obszar in ekran.findChildren(QScrollArea)
                if obszar.widget() is not None and not obszar.isHidden()
            ]
            tresc = max(tresci, default=0)
            if minimum.width() > SZEROKOSC_EKRANU or minimum.height() > WYSOKOSC_EKRANU or tresc > SZEROKOSC_EKRANU:
                za_duze.append(
                    f"{klucz}: minimum {minimum.width()} x {minimum.height()} px, treść przewijana {tresc} px"
                )
                za_duze.extend(_za_szerokie(ekran))
            # Ekran niższy niż jego treść ściska rząd zawijany, a następny widżet zasłania ostatnią linię przycisków.
            okno._stos_ekranow.setCurrentIndex(numer)
            qtbot.wait(20)
            for rzad in ekran.findChildren(RzadZawijany):
                rodzic = rzad.parentWidget()
                if rodzic is None or not rodzic.isVisible():
                    continue
                miejsce = rzad.geometry()
                potrzeba = rzad.heightForWidth(miejsce.width())
                if miejsce.height() < potrzeba:
                    uciete.append(f"{klucz}: rząd ma {miejsce.height()} px wysokości, potrzebuje {potrzeba} px")
        assert not za_duze, (
            f"ekrany większe niż {SZEROKOSC_EKRANU} x {WYSOKOSC_EKRANU} px, okno {okno.width()} x {okno.height()} px:\n"
            + "\n".join(za_duze)
        )
        assert not uciete, "ucięte rzędy przycisków:\n" + "\n".join(uciete)
        assert (okno.width(), okno.height()) == (1180, 820)
    finally:
        watek.zatrzymaj()
        watek.wait()
