"""Ekran „Centrum diagnostyki" — sygnał zwrotny po kliknięciu, gdy
odpowiedź jest ZALEGŁA (podmiot przełączony w trakcie zapytania).
twarz trzecia (martwe przyciski) i twarz druga (błąd
zaległego zlecenia) — ten sam defekt, ta sama łata co
`gui/screens/podatki.py` (patrz `tests/test_gui_podatki_sygnal_zwrotny.py`,
wzorzec skopiowany stąd świadomie).

Ten ekran jest
CELOWO wyłączony z kaskady `OknoGlowne._odswiez_dane` (patrz docstring
modułu `centrum_diagnostyka.py`), więc żadne inne zdarzenie okna
głównego nie ratuje martwego `_przycisk_test`, jeśli `_podmiot_zmieniony`
sam go nie odblokuje."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.centrum_diagnostyka import _POL_STAN, EkranCentrumDiagnostyka
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.diagnostyka import PozycjaDiagnostyki, StanSekretow, StanSystemu
from eliczydlo.uslugi.harmonogram import StanAutomatu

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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranCentrumDiagnostyka:
    e = EkranCentrumDiagnostyka(cfg, watek, parent=okno_z_powloka)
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


def test_zalegly_wynik_po_zmianie_podmiotu_nie_zostawia_martwego_przycisku(ekran, okno_z_powloka, okna):
    """Wymaganie: `_podmiot_zmieniony` musi odblokować
    `_przycisk_test` SAM, natychmiast — ekran jest celowo wyłączony z
    kaskady odświeżania okna głównego, więc nic inny go nie ratuje.

    MUTACJA: usuń `self._ustaw_zajety(False)` z końca
    `_podmiot_zmieniony` (`gui/screens/centrum_diagnostyka.py`) — ta
    asercja `enabled` czerwienieje, reszta pliku zostaje zielona."""
    ekran._przycisk_test.click()
    assert ekran._przycisk_test.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_test.isEnabled() is True
    assert okna == []


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """Wymaganie, twarz druga (»odpowiedź, która przychodzi
    późno«, oś błędu — `_blad` obok `_wynik_gotowy`): błąd zlecenia
    wysłanego PRZED przełączeniem podmiotu nie ma prawa pokazać okna
    komunikatu opisującego podmiot, którego właściciel już nie ogląda.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/centrum_diagnostyka.py`) — ten test
    czerwienieje (okno się pojawia), reszta pliku zostaje zielona."""
    ekran._przycisk_test.click()
    assert ekran._przycisk_test.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_STAN, RuntimeError("błąd z poprzedniego podmiotu"))

    # Uwaga: bez asercji `isEnabled` tutaj — zaległy `_blad` poprawnie
    # WRACA wcześniej (zapadka `przyjmij`), nigdy nie dochodząc do
    # własnego `_ustaw_zajety(False)`, więc stan przycisku w tym miejscu
    # dowodzi WYŁĄCZNIE fixa w `_podmiot_zmieniony` (patrz test wyżej),
    # nie zapadki w `_blad`. Jedynym czystym dowodem zapadki w `_blad`
    # jest brak okna komunikatu.
    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_zalegly_wynik_po_zmianie_podmiotu_nie_wypelnia_ekranu(ekran, okno_z_powloka, okna):
    """Wynik zlecony PRZED przełączeniem podmiotu nie ma prawa wypełnić
    tabeli ani kafli danymi podmiotu, którego właściciel już nie ogląda.

    Stan jest NIEPUSTY (jedna pozycja, certyfikat i zdarzenia z odpowiedzi),
    więc bez zapadki `przyjmij` w `_wynik_gotowy` tabela dostałaby wiersz,
    a kafel certyfikatu zmieniłby tekst z „—” na „nie znaleziono”.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_wynik_gotowy` (`gui/screens/centrum_diagnostyka.py`) —
    ten test czerwienieje (tabela ma wiersz), reszta pliku zostaje zielona."""
    ekran._przycisk_test.click()
    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    stan = StanSystemu(
        pozycje=(PozycjaDiagnostyki("Dysk", "ok", "Miejsce wystarczające (test).", "teraz"),),
        sekrety=StanSekretow(
            certyfikat_obecny=False,
            certyfikat_srodowisko="test",
            certyfikat_wygasa_tekst="",
            certyfikat_dni_do_wygasniecia=None,
            haslo_p12_zaszyfrowane=None,
            haslo_p12_format="",
        ),
        automat=StanAutomatu(
            nazwa_zadania="zadanie-testowe",
            zadanie_w_systemie=None,
            ostatni_udany_pull=None,
            ostatni_start_pulla=None,
            dni_bez_pobrania=None,
            przerwany=False,
        ),
        zdarzenia_24h=0,
        nieudane_operacje=(),
    )
    ekran._wynik_gotowy(_POL_STAN, stan)

    assert ekran._tabela_wyniki.rowCount() == 0
    assert ekran._kafel_certyfikat.text() == "Certyfikat KSeF: —"
    assert ekran._kafel_audyt.text() == "Zdarzenia (24h): —"
    assert ekran._lista_incydentow.count() == 0
    assert okna == []
