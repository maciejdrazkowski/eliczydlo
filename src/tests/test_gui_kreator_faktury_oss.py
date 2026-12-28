"""Kreator faktury w oknie: pola OSS pozycji (rodzaj, stawka państwa, źródło stawki) bez wartości
domyślnych.

Wiersz zbierany z tabeli niesie oznaczenie OSS do `pozycje_z_wierszy`, a wznowiony szkic przywraca
je z `PozycjaFaktury.oss`, bo bez tego wiersz wyszedłby jako poza OSS. Państwo konsumenta to kraj
nabywcy z nagłówka, bez osobnego pola w wierszu.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox  # noqa: E402

from eliczydlo.gui import kreator_faktury as kreator_modul  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.uslugi.faktury import tresc_wystawienia  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.faktury import numeracja  # noqa: E402
from tests.test_faktury_widok import _zapisz_naglowek_i_pozycje  # noqa: E402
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
    # Stawka VAT nie ma wartości z góry (program jej nie zgaduje), więc pozycję wybiera człowiek.
    stawka = tabela.cellWidget(wiersz, kreator_modul._INDEKS_STAWKA)
    assert isinstance(stawka, QComboBox)
    stawka.setCurrentIndex(stawka.findText("23"))
    combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_OSS_RODZAJ)
    assert combo.currentData() == ""

    (pozycja,) = [p for p in dialog._zbierz_pozycje() if p.nazwa == "Usługa doradcza"]
    assert pozycja.oss is None


def test_wznowienie_szkicu_przywraca_oznaczenie_oss(qtbot, watek_gotowy, pomost_zadan):
    """Przerwany szkic z pozycją TBE w bazie wraca z oznaczeniem OSS przez prawdziwe otwarcie kreatora
    (`_pokaz_wznowienie` czyta `pozycja.oss`). Ręczne `_wstaw_wiersz_pozycji` nie sprawdza tej drogi."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Kontrahent OSS",
        nabywca_adres_l1="ul. Testowa 9",
        nabywca_adres_l2="00-900 Testowo",
        brutto="100.00",
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'tbe', oss_stawka_panstwa = '21', "
        "oss_zrodlo_stawki = 'DE: 21 %' WHERE faktura_id = ?",
        (szkic.id,),
    )
    conn.commit()

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)

    (wiersz,) = [w for w in dialog._zbierz_wiersze() if w.nazwa == "Laptop"]
    assert (wiersz.oss_rodzaj, wiersz.oss_stawka_panstwa, wiersz.oss_zrodlo_stawki) == ("tbe", "21", "DE: 21 %")


def test_etykieta_panstwa_oss_pokazuje_kraj_z_naglowka(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._pole_kraj_nabywcy.setText("DE")
    assert "DE" in dialog._etykieta_panstwa_oss.text()
    dialog._pole_kraj_nabywcy.setText("")
    assert "nie podano" in dialog._etykieta_panstwa_oss.text()


def test_tresc_wystawienia_online_bez_numeru_nie_mowi_o_trybie_offline():
    """Status `wyslana` to online czekający na numer z sesji; przed poprawką okno pisało „tryb offline”."""
    assert tresc_wystawienia("FV/2026/2", "wyslana", None) == (
        "Wystawiono fakturę FV/2026/2 — status: wyslana.\n"
        "Numer KSeF: (brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)"
    )


def test_tresc_wystawienia_offline_bez_numeru_zostaje_trybem_offline():
    assert tresc_wystawienia("FV/2026/3", "offline", None) == (
        "Wystawiono fakturę FV/2026/3 — status: offline.\n"
        "Numer KSeF: (brak — tryb offline)"
    )
