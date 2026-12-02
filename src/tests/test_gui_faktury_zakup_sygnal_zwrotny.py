"""Ekran „Faktury zakupu" — sygnał zwrotny po kliknięciu, gdy odpowiedź
jest ZALEGŁA (podmiot przełączony w trakcie zlecenia). 
twarz trzecia (martwe przyciski) i twarz druga (błąd zaległego
zlecenia) — ten sam defekt, ta sama łata co `gui/screens/podatki.py`
(patrz `tests/test_gui_podatki_sygnal_zwrotny.py`, wzorzec skopiowany
stąd świadomie).

Przegląd ekranów nazwał dwa martwe przyciski tego ekranu:
`_przycisk_pobierz`, `_przycisk_odswiez`. Korzeń jest specyficzny dla
tego ekranu: `_podmiot_zmieniony` woła `_wyczysc_siec_niedostepna`,
która sama odblokowuje przyciski TYLKO gdy flaga `_siec_niedostepna`
była prawdą — zlecenie w locie z ZWYKŁEGO powodu (nie awaria sieci)
zostawiało oba przyciski wyłączone na zawsze."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_ksef import PobierzZKSeFDialog
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.faktury_zakup import _POL_PULL, EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"
NIP_B = "9999999999"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek ZBUDOWANY, nieuruchomiony — `run` nigdy nie startuje, więc
    nie ma czego zatrzymywać, a `router_bledow` i sygnał `wynik_gotowy`
    są gotowe już po konstruktorze."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem
    `kontekst_powloki` — tyle, ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranFakturyZakupu:
    e = EkranFakturyZakupu(
        cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"),
        parent=okno_z_powloka,
    )
    qtbot.addWidget(e)
    return e


@pytest.fixture
def okna(monkeypatch) -> list[tuple[str, str]]:
    """Wszystko, co ekran mógłby powiedzieć użytkownikowi — w jednej
    liście, żeby test mógł sprawdzić, że zaległa odpowiedź NIE pokazała
    niczego. Łapie też `pokaz_blad_domenowy` (buduje własny `QMessageBox`
    i woła `.exec` instancyjnie)."""
    zapis: list[tuple[str, str]] = []

    def _statyczne(nazwa):
        def _f(rodzic, tytul, tekst, *a, **k):
            zapis.append((nazwa, f"{tytul}: {tekst}"))
            return QMessageBox.StandardButton.Ok

        return _f

    for nazwa in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, nazwa, staticmethod(_statyczne(nazwa)))
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda self: (
            zapis.append(("exec", f"{self.windowTitle()}: {self.text()}")),
            QMessageBox.StandardButton.Ok,
        )[1],
    )
    return zapis


def test_zalegly_wynik_po_zmianie_podmiotu_nie_zostawia_martwych_przyciskow(
    ekran, okno_z_powloka, okna, monkeypatch
):
    """Wymaganie: `_podmiot_zmieniony` musi odblokować przyciski
    SAM, natychmiast — nie licząc na `_wyczysc_siec_niedostepna`, bo
    jej warunek wstępny (`_siec_niedostepna` prawdą) nie zachodzi tu w
    ogóle: to zwykłe zlecenie PULL, nie awaria sieci.

    MUTACJA: usuń `self._ustaw_zajety(False)` z końca
    `_podmiot_zmieniony` (`gui/screens/faktury_zakup.py`) — te dwie
    asercje `enabled` czerwienieją, reszta pliku zostaje zielona."""
    monkeypatch.setattr(PobierzZKSeFDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    ekran._przycisk_pobierz.click()
    assert ekran._przycisk_pobierz.isEnabled() is False
    assert ekran._przycisk_odswiez.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_pobierz.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True
    assert okna == []


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna, monkeypatch):
    """Wymaganie, twarz druga (»odpowiedź, która przychodzi
    późno«, oś błędu — `_blad` obok `_wynik_gotowy`): błąd zlecenia
    wysłanego PRZED przełączeniem podmiotu nie ma prawa pokazać okna
    komunikatu (ani wpisać stanu 6 „KSeF niedostępny") opisującego
    podmiot, którego właściciel już nie ogląda.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/faktury_zakup.py`) — ten test
    czerwienieje (okno się pojawia), reszta pliku zostaje zielona."""
    monkeypatch.setattr(PobierzZKSeFDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    ekran._przycisk_pobierz.click()
    assert ekran._przycisk_pobierz.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_PULL, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"
    assert not ekran._pusty_stan_siec.isVisibleTo(
        ekran
    ), "stan 6 wpisany dla podmiotu, którego już nie ma"
