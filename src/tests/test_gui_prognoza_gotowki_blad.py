"""Ekran „Prognoza gotówki" — błąd odświeżenia po udanym odczycie.

Wymaganie: gdy drugie „Odśwież" kończy się błędem, karta podsumowania nie może
pokazywać kwot z poprzedniego, udanego odczytu (saldo, prognoza 30 i 90 dni)
ani starego opisu pod trzecią tabelą. Tabele były czyszczone już wcześniej,
a etykiety zostawały, więc właściciel czytał stare kwoty jako aktualne.

Kwoty na etykietach ustawiamy ręcznie, tak jak zrobiłby to udany odczyt; badana
reguła siedzi w warstwie GUI, baza nie ma tu nic do rzeczy.

MUTACJA: usuń wywołanie `self._wyczysc_wyniki()` z `_blad_prognozy`
(`gui/screens/prognoza_gotowki.py`) — test czerwienieje na etykietach saldo."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.prognoza_gotowki import _POL_PROGNOZA, EkranPrognozaGotowki
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A},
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
    """Wątek zbudowany, nieuruchomiony: `router_bledow` i `wynik_gotowy` są gotowe."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranPrognozaGotowki:
    e = EkranPrognozaGotowki(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


@pytest.fixture
def okna(monkeypatch) -> list[tuple[str, str]]:
    """Komunikaty, które ekran pokazał użytkownikowi (okno błędu domenowego też)."""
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


def test_blad_odswiezenia_nie_zostawia_kwot_z_udanego_odczytu(ekran, okna):
    """Udany odczyt pokazał saldo 1 000,00 zł i prognozy; kolejne „Odśwież" kończy
    się błędem. Karta podsumowania ma wtedy myślniki i komunikat NIE WIADOMO, a stary
    opis pod trzecią tabelą znika. Przed poprawką etykiety niosły stare kwoty."""
    ekran._kontekst.wyslij(ekran._watek, _POL_PROGNOZA, lambda: None)
    ekran._pokazano_wyniki(True)
    ekran._etykieta_saldo.setText("Saldo z wyciągów: 1000,00 zł (1 rachunek/rachunki)")
    ekran._etykieta_30.setText("Prognoza na 30 dni (do 2027-01-20): 1500,00 zł")
    ekran._etykieta_90.setText("Prognoza na 90 dni (do 2027-03-20): 2200,00 zł")
    ekran._etykieta_bez_kwoty.setText("Faktury zakupu wchodzą do wydatków okna.")

    ekran._blad_prognozy(_POL_PROGNOZA, RuntimeError("uszkodzony wyciąg"))

    assert ekran._etykieta_saldo.text() == "Saldo z wyciągów: —"
    assert ekran._etykieta_30.text() == "Prognoza na 30 dni: —"
    assert ekran._etykieta_90.text() == "Prognoza na 90 dni: —"
    assert ekran._etykieta_bez_kwoty.text() == ""
    assert ekran._etykieta_uwagi.text() == "NIE WIADOMO — błąd wczytywania prognozy."
    assert okna, "błąd odświeżenia musi pokazać komunikat, nie tylko zmienić etykiety"
