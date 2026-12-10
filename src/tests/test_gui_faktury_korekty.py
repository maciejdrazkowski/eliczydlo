"""Ekran „Korekta faktury” w oknie (brief, pkt 1): przycisk zleca korektę adapterem z napisami,
tą samą funkcją co strona i CLI (`klienci.polecenia.koryguj_fakture_z_formularza`).

Trzy rzeczy dowodzone tutaj:
1. Po potwierdzeniu okno woła DOKŁADNIE adapter z napisami formularza, bez kwot w `gui/`.
2. Anulowanie potwierdzenia nie woła adaptera (nieodwracalne wysłanie wymaga zgody).
3. Okno niczego nie liczy: numer, pozycje i typ idą do adaptera tak, jak wpisano.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import faktury_korekty as ekran_modul
from eliczydlo.gui.screens.faktury_korekty import EkranFakturyKorekty
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model

_NIP = "1122003017"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": _NIP, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _ekran(qtbot, cfg, watek) -> EkranFakturyKorekty:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test", entity_id=_NIP)
    ekran = EkranFakturyKorekty(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def _wypelnij(ekran: EkranFakturyKorekty) -> None:
    ekran._numer.setText("FV/2026/2")
    ekran._przyczyna.setText("Błędna cena na fakturze pierwotnej")
    ekran._data_wystawienia.setText("2026-10-19")
    ekran._pozycje.setPlainText("1:900,00")


def test_potwierdzony_przycisk_zleca_korekte_adapterem_z_napisami(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij(ekran)

    wolania: list[dict] = []

    def _przechwyc(*args, **kwargs):
        wolania.append(kwargs)
        return None

    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", _przechwyc)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KORYGUJ, timeout=5000):
        ekran._przycisk_koryguj.click()

    assert len(wolania) == 1
    assert wolania[0]["numer_korygowanej"] == "FV/2026/2"
    assert wolania[0]["pozycje"] == ["1:900,00"]
    assert wolania[0]["typ_korekty"] == 1
    assert wolania[0]["przyczyna"] == "Błędna cena na fakturze pierwotnej"
    assert wolania[0]["data_wystawienia"] == "2026-10-19"
    assert wolania[0]["kwota_zaplaty"] is None
    assert wolania[0]["termin"] is None


def test_anulowane_potwierdzenie_nie_zleca_korekty(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij(ekran)

    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", lambda *a, **k: wolania.append(k))
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: False)

    ekran._przycisk_koryguj.click()

    assert wolania == []
    assert ekran._przycisk_koryguj.isEnabled() is True
