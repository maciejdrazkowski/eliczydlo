"""Ekran „Kartoteki — Rachunki bankowe" — zaległy błąd po zmianie
podmiotu (twarz druga — oś okna błędu, `_blad` obok
`_wynik_gotowy`): błąd zlecenia wysłanego PRZED przełączeniem podmiotu
nie ma prawa pokazać okna komunikatu opisującego podmiot, którego
właściciel już nie ogląda.

`_podmiot_zmieniony` tego ekranu przelicza stan przez `self._pokaz`
bezwarunkowo — ta łata domyka WYŁĄCZNIE oś okna błędu, nie oś martwych
przycisków (ta jest już zamknięta).

Atrapa okna z powłoką i wątek zbudowany-ale-nieuruchomiony: ten sam
wzorzec co `tests/test_gui_srodki_trwale_sygnal_zwrotny.py`/`tests/
test_gui_podatki_sygnal_zwrotny.py` — badana reguła siedzi w warstwie
GUI, baza nie ma tu nic do rzeczy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.rachunki_bankowe import (
    _POL_DODAJ,
    _POL_LISTA,
    EkranRachunkiBankowe,
    _DodajRachunekDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"
NIP_B = "9999999999"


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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranRachunkiBankowe:
    """Konstruktor samoładujący się (`self._pokaz` w `__init__`) już
    wysyła `_POL_LISTA` — kolejka rewizji jest więc uzbrojona bez
    dodatkowego wywołania."""
    e = EkranRachunkiBankowe(cfg, watek, parent=okno_z_powloka)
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


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """Wymaganie: błąd zlecenia wysłanego PRZED przełączeniem
    podmiotu nie ma prawa pokazać okna komunikatu opisującego podmiot,
    którego właściciel już nie ogląda.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/rachunki_bankowe.py`) — ten test
    czerwienieje (okno się pojawia)."""
    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_LISTA, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_biezacy_blad_po_dodaniu_rachunku_pokazuje_okno_i_odblokowuje_ekran(
    ekran, okna, monkeypatch
):
    """R073#3, kontrola dodatnia: błąd bieżącego zlecenia (bez zmiany podmiotu) daje DOKŁADNIE jedno okno,
    zdejmuje zasłonę i włącza „+ Dodaj rachunek…”. Zlecenie idzie prawdziwą drogą `_dodaj_rachunek` do kolejki
    rewizji; odpowiedź wątku (błąd IBAN-u) podaje test przez `_blad`, bo wątek tego modułu nie jest uruchomiony."""

    def wypelnij_i_zaakceptuj(self):
        self._nazwa.setText("Testowa Firma")
        self._iban.setText("PL61109010140000071219812875")  # zła suma kontrolna
        self._bank.setText("Bank Testowy")
        self._waluta.setText("PLN")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_DodajRachunekDialog, "exec", wypelnij_i_zaakceptuj)
    ekran._dodaj_rachunek()
    assert not ekran._przycisk_dodaj.isEnabled()
    assert not ekran._zaslona.isHidden()

    ekran._blad(_POL_DODAJ, RuntimeError("IBAN ma błędną sumę kontrolną"))

    assert len(okna) == 1
    assert ekran._przycisk_dodaj.isEnabled()
    assert ekran._zaslona.isHidden()
