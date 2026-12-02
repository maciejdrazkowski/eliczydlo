"""Ekran „Centrum systemu > Ustawienia firmy" — sygnał zwrotny po
kliknięciu, gdy odpowiedź jest ZALEGŁA (podmiot przełączony w trakcie
zapytania).: PARA fixów,
nie jeden.

`_podmiot_zmieniony` nie wołała `_ustaw_zajety(False)` w ogóle — dziś
JEDYNYM mechanizmem, który odblokowuje `_przycisk_zapisz`/
`_przycisk_anuluj`/`_przycisk_odswiez` po zaległej odpowiedzi, jest
nieuzbrojony `_blad`, który wykonuje `_ustaw_zajety(False)`
BEZWARUNKOWO. Dodanie samej zapadki do `_blad`, bez jednoczesnego
dopisania `_ustaw_zajety(False)` do `_podmiot_zmieniony`, zamieniłoby
ekran, który się myli, w ekran martwy — dokładnie ta pułapka.
Oba fixy muszą wejść razem i być dowiedzione
osobno, każdy własną mutacją."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.centrum_ustawienia_firmy import (
    _POL_DANE,
    EkranCentrumUstawieniaFirmy,
)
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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranCentrumUstawieniaFirmy:
    e = EkranCentrumUstawieniaFirmy(cfg, watek, parent=okno_z_powloka)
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
    """Wymaganie: `_podmiot_zmieniony` musi odblokować przyciski SAM,
    natychmiast — nie licząc na to, że zaległy `_blad` zrobi to
    przypadkiem, bo po dodaniu zapadki przestanie.

    MUTACJA: usuń `self._ustaw_zajety(False)` z końca
    `_podmiot_zmieniony` (`gui/screens/centrum_ustawienia_firmy.py`) —
    te trzy asercje `enabled` czerwienieją, reszta pliku zostaje
    zielona."""
    ekran.odswiez()
    assert ekran._przycisk_zapisz.isEnabled() is False
    assert ekran._przycisk_anuluj.isEnabled() is False
    assert ekran._przycisk_odswiez.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_zapisz.isEnabled() is True
    assert ekran._przycisk_anuluj.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True
    assert okna == []


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """Wymaganie, druga połowa łaty (oś błędu — `_blad` obok
    `_wynik_gotowy`): błąd zlecenia wysłanego PRZED przełączeniem
    podmiotu nie ma prawa pokazać okna komunikatu opisującego podmiot,
    którego właściciel już nie ogląda.

    Celowo bez asercji `isEnabled` tutaj: zaległy `_blad` poprawnie
    WRACA wcześniej (zapadka), nigdy nie dochodząc do własnego
    `_ustaw_zajety(False)`, więc stan przycisku w tym miejscu dowodziłby
    WYŁĄCZNIE fixa w `_podmiot_zmieniony` (patrz test wyżej), nie
    zapadki w `_blad`.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/centrum_ustawienia_firmy.py`) — ten
    test czerwienieje (okno się pojawia), reszta pliku zostaje zielona."""
    ekran.odswiez()
    assert ekran._przycisk_odswiez.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_DANE, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"
