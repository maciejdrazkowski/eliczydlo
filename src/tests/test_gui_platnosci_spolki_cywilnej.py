"""Ekran „Płatności” (krok 6) spółki cywilnej w oknie: w tabeli zostaje VAT spółki, bez PIT-36L i
składki zdrowotnej wspólników, a zaliczki wspólników są w banerze jako informacja, bez wiersza i bez
kodu QR. Okno woła tę samą funkcję co CLI i strona (`klienci.polecenia.pobierz_platnosci_miesiaca`).

Okno i jego testy idą tylko w Actions (`tests.yml`), lokalnie wystarczy `py_compile`.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.screens.platnosci_miesiaca import _POL_PLATNOSCI, EkranPlatnosciMiesiaca
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import kontekst_testowy, oznacz_profil_vat

NIP_SPOLKA_CYWILNA = "6312000059"
OKRES = "2026-09"


def _zaloz(katalog: Path, rejestr: Path):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test płatności spółki", nip=NIP_SPOLKA_CYWILNA),
        nip=NIP_SPOLKA_CYWILNA,
        nazwa="Spółka cywilna",
        data_rozpoczecia=date(2026, 1, 1),
        sekrety_katalog=(katalog.parent / "sekrety").as_posix(),
        rejestr=rejestr,
        forma_prawna="sp_cywilna",
    )


@pytest.fixture
def cywilna(tmp_path, _rejestr_podmiotow_pod_tmp):
    (tmp_path / "sekrety").mkdir()
    wynik = _zaloz(tmp_path / "firma-cywilna", _rejestr_podmiotow_pod_tmp)
    # Bez profilu VAT płatności nie mają wiersza VAT („VAT nie dotyczy”), a test go oczekuje.
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        oznacz_profil_vat(conn)
    finally:
        conn.close()
    return wynik


def test_ekran_platnosci_spolki_cywilnej_vat_bez_pit_i_zaliczki_w_banerze(qtbot, cywilna, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_PLATNOSCI, timeout=5000):
            ekran._pokaz()
        qtbot.waitUntil(lambda: ekran._tabela.rowCount() > 0, timeout=5000)

        teksty_wierszy = [
            ekran._tabela.item(wiersz, 0).text() for wiersz in range(ekran._tabela.rowCount())
        ]
        assert len(teksty_wierszy) == 1
        assert "VAT" in teksty_wierszy[0]
        assert "PIT-36L" not in ekran._baner.text()
        assert "Zaliczki PIT wspólników za 2026-09 nie są policzone" in ekran._baner.text()
    finally:
        watek.zatrzymaj()
        watek.wait()
