"""Ekran „Centrum systemu — Backup" — zaległy błąd po zmianie podmiotu
(twarz druga — oś okna błędu, `_blad` obok
`_wynik_gotowy`): błąd zlecenia wysłanego PRZED przełączeniem podmiotu
nie ma prawa pokazać okna komunikatu opisującego podmiot, którego
właściciel już nie ogląda — każdy podmiot ma własną bazę i własny
katalog `dane/backup/`, więc pomylenie tu byłoby
pomyleniem cudzej kopii zapasowej.

`_podmiot_zmieniony` tego ekranu czyści widok i woła
`self._ustaw_stan_przyciskow` bezwarunkowo — ta łata domyka oś okna błędu
oraz oś wyniku (`_wynik_gotowy`, test na końcu pliku), nie oś martwych przycisków
(ta jest już zamknięta).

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
from eliczydlo.gui.screens.centrum_backup import _POL_STAN, EkranCentrumBackup
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.backup import StanKopii, ZrzutLokalny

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
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranCentrumBackup:
    e = EkranCentrumBackup(cfg, watek, parent=okno_z_powloka)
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

    `EkranCentrumBackup` nie samoładuje się w `__init__` (`odswiez`
    woła się z zewnątrz) — zlecenie do kolejki rewizji wysyłamy więc
    wprost, tym samym wywołaniem, którego użyłby `odswiez`.

    `RuntimeError`, nie `BackupError`: `_blad` ma osobną
    gałąź (stan 9) dla braku `[backup]` w config.toml, która NIE otwiera
    okna nawet dla aktualnej odpowiedzi — ten test mierzy ścieżkę
    zwykłego błędu domenowego, nie tamten stan.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/centrum_backup.py`) — ten test
    czerwienieje (okno się pojawia)."""
    ekran._kontekst.wyslij(ekran._watek, _POL_STAN, lambda: None)

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_STAN, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_zalegly_wynik_po_zmianie_podmiotu_nie_wypelnia_ekranu(ekran, okno_z_powloka):
    """Stan kopii zlecony PRZED przełączeniem podmiotu nie wraca na ekran po
    przełączeniu: `_stan_biezacy` i kafel ostatniej kopii zostają takie, jak po
    `_podmiot_zmieniony`, czyli bez zrzutu z poprzedniego podmiotu.

    Stan jest NIEPUSTY (jeden zrzut), więc bez zapadki `przyjmij` w
    `_wynik_gotowy` tabela i kafel pokazałyby kopię cudzego podmiotu.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_wynik_gotowy` (`gui/screens/centrum_backup.py`) — ten test
    czerwienieje (`_stan_biezacy` ustawiony), reszta pliku zostaje zielona."""
    ekran._kontekst.wyslij(ekran._watek, _POL_STAN, lambda: None)
    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    stan = StanKopii(
        zrzuty=(
            ZrzutLokalny(
                nazwa_pliku="eliczydlo-1111111111-20261201T100000Z.db",
                data_tekst="2026-12-01 10:00 UTC",
                rozmiar_tekst="1 KB",
                sha256="0" * 64,
                wyslany_do=(),
            ),
        ),
        cele=(),
        crypt_gotowy=True,
        powod_blokady_wysylki="",
        ostatnie_odtworzenie="",
    )
    ekran._wynik_gotowy(_POL_STAN, stan)

    assert ekran._stan_biezacy is None
    assert ekran._kafel_ostatnia.text() == "Ostatnia kopia: —"
