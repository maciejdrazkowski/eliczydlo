"""Ekran „Zamknięcia" — zaległy błąd po zmianie podmiotu (
twarz druga — oś okna błędu, `_blad` obok `_wynik_gotowy`): błąd
zlecenia wysłanego PRZED przełączeniem podmiotu nie ma prawa pokazać
okna komunikatu opisującego podmiot, którego właściciel już nie ogląda.

`_podmiot_zmieniony` tego ekranu woła `self._ustaw_stan_przyciskow`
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
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.zamkniecia import _POL_STAN_MIESIACA, EkranZamkniecia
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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranZamkniecia:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    e = EkranZamkniecia(cfg, watek, stan, parent=okno_z_powloka)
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

    `EkranZamkniecia` nie samoładuje się w `__init__` (`odswiez` woła
    się z zewnątrz) — zlecenie do kolejki rewizji wysyłamy więc wprost,
    tym samym wywołaniem, którego użyłby `odswiez`.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/zamkniecia.py`) — ten test
    czerwienieje (okno się pojawia)."""
    ekran._kontekst.wyslij(ekran._watek, _POL_STAN_MIESIACA, lambda: None)

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_STAN_MIESIACA, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_swiezy_blad_tego_samego_podmiotu_pokazuje_jedno_okno(ekran, okna):
    """Kontrola dodatnia do testu wyżej: ten sam rodzaj błędu bez przełączenia podmiotu ma pokazać
    dokładnie jedno okno z treścią wyjątku. Bez niej test „zaległy błąd nie pokazuje okna” byłby zielony
    także przy bezwarunkowym `return` na początku `_blad`. Ręcznie: jedno okno, treść „błąd z bieżącego podmiotu”.

    MUTACJA: `EkranZamkniecia._blad` zaczyna się od bezwarunkowego `return` — ten test czerwienieje (zero okien)."""
    ekran._kontekst.wyslij(ekran._watek, _POL_STAN_MIESIACA, lambda: None)

    ekran._blad(_POL_STAN_MIESIACA, RuntimeError("błąd z bieżącego podmiotu"))

    assert len(okna) == 1, okna
    assert "błąd z bieżącego podmiotu" in okna[0][1]
