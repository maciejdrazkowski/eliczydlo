"""Ekran „Rozliczenie miesiąca — Wyliczenia" — zaległy błąd po zmianie
podmiotu (twarz druga — oś okna błędu, `_blad` obok
`_wynik_gotowy`): błąd zlecenia wysłanego PRZED przełączeniem podmiotu
nie ma prawa pokazać okna komunikatu ANI nadpisać baneru opisem stanu,
który nie dotyczy podmiotu widocznego już na ekranie.

`_blad` dla `_POL_STAN`/`_POL_WYLICZENIA` wpisuje TRWAŁY baner „Błąd
odczytu — wyliczenia są nieznane" w `_baner`. Bez zapadki zaległy błąd
podmiotu A mógłby nadpisać tym napisem baner podmiotu B, mimo że dane B
są już na ekranie prawidłowe.

Komentarz obok tej gałęzi twierdził wcześniej, że zapadka chroni też
przed pomyleniem MIESIĘCY tego samego podmiotu („właściciel właśnie
zażądał sierpnia i dostał błąd, nie liczbę") — nieprawda: `KontekstPowloki
._rewizja` podbija się WYŁĄCZNIE w `przelacz_podmiot`, więc dwa
zlecenia dla dwóch różnych miesięcy tego samego podmiotu niosą tę samą
rewizję i oba przechodzą `przyjmij`. Ten test sprawdza wyłącznie oś
podmiotu, jedyną, którą mechanizm faktycznie zamyka.

`_podmiot_zmieniony` tego ekranu woła `self._ustaw_stan_przyciskow`
bezwarunkowo — ta łata domyka WYŁĄCZNIE oś okna błędu/baneru, nie oś
martwych przycisków (ta jest już zamknięta).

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
from eliczydlo.gui.screens.wyliczenia_miesiaca import _POL_STAN, EkranWyliczeniaMiesiaca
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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranWyliczeniaMiesiaca:
    e = EkranWyliczeniaMiesiaca(cfg, watek, parent=okno_z_powloka)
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


def test_zalegly_blad_po_zmianie_podmiotu_nie_zmienia_baneru_ani_nie_pokazuje_okna(
    ekran, okno_z_powloka, okna
):
    """Wymaganie: błąd zlecenia wysłanego dla podmiotu A, który
    wraca PO przełączeniu na podmiot B, nie ma prawa ani pokazać okna
    komunikatu, ani nadpisać baneru „Błąd odczytu" — właściciel patrzy
    już na dane B, prawidłowo pokazane.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/wyliczenia_miesiaca.py`) — ten test
    czerwienieje (baner się nadpisuje ORAZ okno się pojawia — jedna
    czerwona asercja wystarczy, obie mierzą ten sam defekt)."""
    ekran._kontekst.wyslij(ekran._watek, _POL_STAN, lambda: None)

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    tekst_biezacy = "Wyliczenia zakończone dla 2026-08 — wszystkie kwoty policzone na żywo, nic nie zostało zapisane."
    ekran._baner.setText(tekst_biezacy)

    ekran._blad(_POL_STAN, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"
    assert ekran._baner.text() == tekst_biezacy, (
        "zaległy błąd nadpisał baner wyliczeń prawidłowo już pokazanego "
        f"podmiotu — treść po wywołaniu: {ekran._baner.text()!r}"
    )
