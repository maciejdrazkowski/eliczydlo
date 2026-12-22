"""Kreator faktury w oknie: pola OSS pozycji (rodzaj, stawka państwa, źródło stawki) bez wartości
domyślnych.

Wiersz zbierany z tabeli niesie oznaczenie OSS do `pozycje_z_wierszy`, a wznowiony szkic przywraca
je z `PozycjaFaktury.oss`, bo bez tego wiersz wyszedłby jako poza OSS. Państwo konsumenta to kraj
nabywcy z nagłówka, bez osobnego pola w wierszu.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox  # noqa: E402

from eliczydlo.gui import kreator_faktury as kreator_modul  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.oss.model import OssPozycja  # noqa: E402
from tests.test_gui_faktury_sprzedaz import watek_gotowy  # noqa: E402,F401 (fikstura)


def _kreator(qtbot, pomost_zadan, cfg, watek) -> KreatorFakturyDialog:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    return dialog


def test_wiersz_z_wybranym_oss_niesie_oznaczenie_do_zbierania(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._dodaj_pozycje()
    tabela = dialog._tabela_pozycji
    wiersz = tabela.rowCount() - 1
    combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_OSS_RODZAJ)
    assert isinstance(combo, QComboBox)
    combo.setCurrentIndex(combo.findData("wsto"))
    tabela.item(wiersz, kreator_modul._INDEKS_OSS_STAWKA).setText("19")
    tabela.item(wiersz, kreator_modul._INDEKS_OSS_ZRODLO).setText("DE: 19 %")

    zebrane = dialog._zbierz_wiersze()[wiersz]
    assert (zebrane.oss_rodzaj, zebrane.oss_stawka_panstwa, zebrane.oss_zrodlo_stawki) == (
        "wsto",
        "19",
        "DE: 19 %",
    )
    # Wiersz, którego nikt nie oznaczył, niesie pusty rodzaj: to brak oznaczenia, nie wartość domyślna.
    assert dialog._zbierz_wiersze()[0].oss_rodzaj == ""


def test_pusty_rodzaj_oss_to_pozycja_poza_oss_a_nie_zgadniete_wsto(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._dodaj_pozycje()
    tabela = dialog._tabela_pozycji
    wiersz = tabela.rowCount() - 1
    tabela.item(wiersz, kreator_modul._INDEKS_NAZWA).setText("Usługa doradcza")
    tabela.item(wiersz, kreator_modul._INDEKS_CENA).setText("100,00")
    combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_OSS_RODZAJ)
    assert combo.currentData() == ""

    (pozycja,) = [p for p in dialog._zbierz_pozycje() if p.nazwa == "Usługa doradcza"]
    assert pozycja.oss is None


def test_wznowienie_szkicu_przywraca_oznaczenie_oss(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._wstaw_wiersz_pozycji(
        "Usługa", "1", "szt", "100,00", "np I", False, OssPozycja("tbe", Decimal("21"), "DE: 21 %")
    )
    zebrane = dialog._zbierz_wiersze()[-1]
    assert (zebrane.stawka_vat, zebrane.oss_rodzaj, zebrane.oss_stawka_panstwa, zebrane.oss_zrodlo_stawki) == (
        "np I",
        "tbe",
        "21",
        "DE: 21 %",
    )


def test_etykieta_panstwa_oss_pokazuje_kraj_z_naglowka(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._pole_kraj_nabywcy.setText("DE")
    assert "DE" in dialog._etykieta_panstwa_oss.text()
    dialog._pole_kraj_nabywcy.setText("")
    assert "nie podano" in dialog._etykieta_panstwa_oss.text()


def test_tresc_wystawienia_online_bez_numeru_nie_mowi_o_trybie_offline():
    """Status `wyslana` to online czekający na numer z sesji; przed poprawką okno pisało „tryb offline”."""
    assert KreatorFakturyDialog._tresc_wystawienia("FV/2026/2", "wyslana", None) == (
        "Wystawiono fakturę FV/2026/2 — status: wyslana.\n"
        "Numer KSeF: (brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)"
    )


def test_tresc_wystawienia_offline_bez_numeru_zostaje_trybem_offline():
    assert KreatorFakturyDialog._tresc_wystawienia("FV/2026/3", "offline", None) == (
        "Wystawiono fakturę FV/2026/3 — status: offline.\n"
        "Numer KSeF: (brak — tryb offline)"
    )
