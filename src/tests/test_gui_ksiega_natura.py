"""Okno KPiR: przycisk „Wynagrodzenie w naturze” działa tylko przy wpisie z kolumną 14.

Kwotę z dialogu zapisuje `okno_glowne` przez tę samą funkcję co CLI i strona; tu sprawdzamy
sygnał, który do niej prowadzi, oraz stan przycisku przy wybranym wierszu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db  # noqa: E402
from eliczydlo.gui.screens import ksiega as ekran_modul  # noqa: E402
from eliczydlo.gui.screens.ksiega import EkranKsiega  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from eliczydlo.kpir import widok as kpir_widok  # noqa: E402


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _ksiega_z_wynagrodzeniem(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_wynagrodzenia_listy(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 31),
        numer_dowodu="Lista płac nr 1",
        opis="Lista płac nr 1 za 08.2026",
        kol14=Decimal("4826.00"),
        zrodlo_id=1,
    )
    return kpir_widok.wiersze_roku(conn, 2026)


def _zaznacz_wiersz(ekran, wiersz):
    """Zaznacza wiersz w tabeli jak klik użytkownika: sygnał selectionChanged sam ustawia szczegóły i przycisk."""
    for numer in range(ekran._model.rowCount()):
        if ekran._model.wiersz(numer) == wiersz:
            ekran._tabela.selectRow(numer)
            return
    raise AssertionError(f"wiersz {wiersz.id} nie jest w tabeli")


def test_przycisk_natury_aktywny_tylko_przy_wierszu_z_kol14(qtbot, conn):
    wiersze = _ksiega_z_wynagrodzeniem(conn)
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)

    wynagrodzenie = next(w for w in wiersze if w.kol14_wynagrodzenia != 0)
    zwykly = next(w for w in wiersze if w.kol14_wynagrodzenia == 0)

    _zaznacz_wiersz(ekran, wynagrodzenie)
    assert ekran._przycisk_natura.isEnabled() is True

    _zaznacz_wiersz(ekran, zwykly)
    assert ekran._przycisk_natura.isEnabled() is False


def test_zatwierdzona_kwota_idzie_sygnalem_z_id_wpisu(qtbot, conn, monkeypatch):
    wiersze = _ksiega_z_wynagrodzeniem(conn)
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)
    wynagrodzenie = next(w for w in wiersze if w.kol14_wynagrodzenia != 0)
    _zaznacz_wiersz(ekran, wynagrodzenie)

    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("4826,00", True))
    with qtbot.waitSignal(ekran.natura_zadana, timeout=1000) as zlapany:
        ekran._zadaj_nature()
    assert zlapany.args == [wynagrodzenie.id, "4826,00"]


def test_anulowany_dialog_nie_emituje_sygnalu(qtbot, conn, monkeypatch):
    wiersze = _ksiega_z_wynagrodzeniem(conn)
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)
    _zaznacz_wiersz(ekran, next(w for w in wiersze if w.kol14_wynagrodzenia != 0))

    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("", False))
    emisje = []
    ekran.natura_zadana.connect(lambda *args: emisje.append(args))
    ekran._zadaj_nature()
    assert emisje == []
