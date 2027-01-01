"""Ekran „Skrzynka pracy" dla spółki ze sprzedażą z podmiotem powiązanym.

Pozycja TPR idzie z tej samej usługi co CLI (`uslugi.skrzynka.terminy_podmiotu`),
więc test mierzy to, co widać w zakładce „Terminy": tytuł, termin i zdanie
z dopiskiem o złożeniu poza programem. Dane wpisuje się do bazy tak, jak
robi to program: okres obrotowy i sprzedaż z `tp = 1` w rejestrze VAT.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from eliczydlo.core import db
from eliczydlo.gui.screens import skrzynka as modul_ekranu
from eliczydlo.gui.screens.skrzynka import EkranSkrzynka
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.skrzynka import KATEGORIE
from tests.stare_fikstury import oznacz_podmiot
from tests.test_gui_skrzynka import OKRES, _cfg

_POL_SKRZYNKA = modul_ekranu._POL_SKRZYNKA
_TYTUL_TPR = "Informacja TPR za okres obrotowy „2027” (art. 11t ust. 1 ustawy o CIT)"


@pytest.fixture
def spolka_z_tp(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["firma"]["forma_prawna"] = "sp_zoo"
    sciezka_bazy = tmp_path / "test.db"

    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO okres_obrotowy (nazwa, data_od, data_do) VALUES ('2027', '2027-01-01', '2027-12-31')"
    )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria) VALUES ('FV/2027/1', 2027, 1, 'FV')"
    )
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, tp) "
        "VALUES ('2027-03', 1, '1111111111', 'Nabywca', 'FV/2027/1', '2027-03-15', 1)"
    )
    conn.commit()
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_skrzynka_spolki_pokazuje_informacje_tpr_w_zakladce_terminy(
    qtbot, spolka_z_tp, pomost_zadan
) -> None:
    cfg, watek = spolka_z_tp
    ekran = EkranSkrzynka(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText(OKRES)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    skrzynka = ekran._skrzynka
    assert skrzynka is not None
    tpr = [p for p in skrzynka.pozycje if p.tytul == _TYTUL_TPR]
    assert len(tpr) == 1
    assert tpr[0].kategoria == "Terminy"
    assert tpr[0].termin == date(2028, 11, 30)
    assert "przekroczono progi dokumentacyjne" in tpr[0].zdanie
    assert "Program nie wytwarza tego pliku" in tpr[0].zdanie

    ekran._zakladki.setCurrentIndex(1 + KATEGORIE.index("Terminy"))
    teksty = {
        ekran._tabela.item(wiersz, kolumna).text()
        for wiersz in range(ekran._tabela.rowCount())
        for kolumna in range(ekran._tabela.columnCount())
        if ekran._tabela.item(wiersz, kolumna) is not None
    }
    assert any(_TYTUL_TPR in tekst for tekst in teksty)
