"""Ekran „Kontrahenci" — sygnał zwrotny po kliknięciu, gdy odpowiedź jest
ZALEGŁA (podmiot przełączony w trakcie zapytania). twarz
trzecia (martwe przyciski) i twarz druga (błąd zaległego zlecenia)
zaadresowane RAZEM dla tego ekranu — ten sam defekt, ta sama łata co
`gui/screens/podatki.py`/`gui/screens/vat_jpk.py` (patrz
`tests/test_gui_podatki_sygnal_zwrotny.py`, wzorzec skopiowany stąd
świadomie, nie wymyślony od nowa).

Przegląd ekranów nazwał trzy martwe przyciski tego ekranu:
`_przycisk_sprawdz`, `_przycisk_odswiez`, `_przycisk_sprawdz_rachunek` —
wszystkie trzy bramkowane JEDNĄ wspólną flagą `_ustaw_zajety`, więc
jedno zlecenie w locie (np. „Sprawdź NIP") demonstruje defekt wszystkich
naraz."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.kontrahenci import _POL_SPRAWDZ, EkranKontrahenci
from eliczydlo.gui.stan_aplikacji import StanAplikacji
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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranKontrahenci:
    e = EkranKontrahenci(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"), parent=okno_z_powloka)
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
    ekran, okno_z_powloka, okna
):
    """Wymaganie: `_podmiot_zmieniony` musi odblokować przyciski
    SAM, natychmiast — nie licząc na to, że zaległa odpowiedź kiedyś
    wróci i to zrobi za niego (nie wróci: `przyjmij` ją odrzuci).

    MUTACJA: usuń `self._ustaw_zajety(False)` z końca
    `_podmiot_zmieniony` (`gui/screens/kontrahenci.py`) — te trzy
    asercje enabled czerwienieją, reszta pliku zostaje zielona."""
    ekran._pole_nip.setText("1122003081")
    ekran._przycisk_sprawdz.click()
    assert ekran._przycisk_sprawdz.isEnabled() is False
    assert ekran._przycisk_odswiez.isEnabled() is False
    assert ekran._przycisk_sprawdz_rachunek.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_sprawdz.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True
    assert ekran._przycisk_sprawdz_rachunek.isEnabled() is True
    assert okna == []


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """Wymaganie, twarz druga (»odpowiedź, która przychodzi
    późno«, oś błędu — `_blad` obok `_wynik_gotowy`): błąd zlecenia
    wysłanego PRZED przełączeniem podmiotu nie ma prawa pokazać okna
    komunikatu opisującego podmiot, którego właściciel już nie ogląda.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/kontrahenci.py`) — ten test
    czerwienieje (okno się pojawia), reszta pliku zostaje zielona."""
    ekran._pole_nip.setText("1122003081")
    ekran._przycisk_sprawdz.click()
    assert ekran._przycisk_sprawdz.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_SPRAWDZ, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_brak_polaczenia_przy_liscie_do_zaplaty_daje_baner_a_nie_okno(ekran, okna):
    """Lista „Do zapłaty” idzie przez serwer. Gdy połączenia brak, odczyt zwraca odmowę braku połączenia: ekran
    pokazuje baner i nie otwiera okna błędu, bo to stan łącza, a nie błąd danych.
    Ręcznie: odmowa `okno.brak_polaczenia` jako odpowiedź na zlecenie listy „Do zapłaty”.
    Oczekiwane: `okna` puste, baner nie jest ukryty.
    Na kodzie sprzed poprawki `_blad` pokazuje okno błędu z tą odmową, a banera nie ma, więc asercja pada."""
    from eliczydlo.bledy import OknoError
    from eliczydlo.gui.bez_polaczenia import KOD_BRAK_POLACZENIA
    from eliczydlo.gui.screens.kontrahenci import _POL_DO_ZAPLATY

    ekran._blad(_POL_DO_ZAPLATY, OknoError("Brak połączenia z serwerem.", kod=KOD_BRAK_POLACZENIA))

    assert okna == []
    assert not ekran._banner_do_zaplaty.isHidden()
