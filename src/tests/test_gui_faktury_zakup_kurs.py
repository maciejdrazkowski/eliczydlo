"""Ekran Faktury zakupu: przycisk „Uzupełnij kurs NBP" dla faktury KSeF w walucie obcej bez kursu.

Dowodzi trzech rzeczy: okno woła DOKŁADNIE tę funkcję usługową, którą woła `ksef uzupelnij-kurs`
(reguła 4); przycisk jest wyłączony dla faktury w PLN; anulowanie dialogu nie woła usługi.
Uruchamiane wyłącznie przez GitHub Actions (testy okna nie biegną lokalnie)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from decimal import Decimal

from PySide6.QtWidgets import QDialog

from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.test_gui_faktury_zakup_pominiecie import (  # noqa: F401 (fixtura watek_gotowy)
    _ekran,
    _wstaw_fakture_zakupu,
    _zaznacz_pierwszy,
    watek_gotowy,
)

_NIP = "1122003017"


def _wstaw_fakture_eur_bez_kursu(conn) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, zrodlo
        ) VALUES (1, 'KSEF-EUR-1', 'FV/EUR/09/2026', '1112223344', 'Dostawca Testowy', ?,
                  '2026-09-08', '2026-09-08', '2026-09-08', '2026-09-08',
                  '100.00', '0.00', '100.00', 'EUR', 'zakup.xml', 'ok', 'ksef')
        """,
        (_NIP,),
    )
    conn.commit()


class _DialogKursu(QDialog):
    """Podstawiony `UzupelnijKursZakupuDialog`: zwraca kurs i tabelę bez otwierania okna."""

    wynik = QDialog.DialogCode.Accepted

    def __init__(self, wiersz, parent=None) -> None:
        super().__init__(parent)
        self.wiersz = wiersz

    def exec(self):  # type: ignore[override]
        return self.wynik

    def kurs(self) -> str:
        return "4,3100"

    def tabela(self) -> str:
        return "170/A/NBP/2026"


def test_przycisk_wola_te_sama_funkcje_uslugowa_co_cli(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek = watek_gotowy
    _wstaw_fakture_eur_bez_kursu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_kurs.isEnabled()

    wolania: list[tuple] = []

    def _przechwyc(cfg_, conn_, faktura_id, *, kurs, tabela, kontekst):
        wolania.append((faktura_id, kurs, tabela))
        return Decimal("431.00")

    monkeypatch.setattr(uslugi_ksef, "uzupelnij_kurs_faktury", _przechwyc)
    monkeypatch.setattr(ekran_modul, "UzupelnijKursZakupuDialog", _DialogKursu)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_KURS,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        ekran._przycisk_kurs.click()

    assert wolania == [(1, "4,3100", "170/A/NBP/2026")]


def test_przycisk_nieaktywny_dla_faktury_w_pln(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    assert not ekran._przycisk_kurs.isEnabled()


def test_anulowanie_dialogu_nie_wola_uslugi(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek = watek_gotowy
    _wstaw_fakture_eur_bez_kursu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    wolania: list[tuple] = []
    monkeypatch.setattr(uslugi_ksef, "uzupelnij_kurs_faktury", lambda *a, **k: wolania.append((a, k)))

    class _DialogAnulowany(_DialogKursu):
        wynik = QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_modul, "UzupelnijKursZakupuDialog", _DialogAnulowany)
    ekran._przycisk_kurs.click()

    assert wolania == []
