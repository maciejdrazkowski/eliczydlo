"""Okno przemieszczeń i call-off: etykiety punktów z ustawy i dialog zdarzeń wysyłki. Bez PySide6
plik się pomija. Dialog niczego nie wysyła: zbiera napisy dla tej samej funkcji co CLI i strona."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog  # noqa: E402

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.gui import dialogi_ksef  # noqa: E402
from eliczydlo.gui.screens import faktury_zakup as ekran_modul  # noqa: E402
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia  # noqa: E402
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN  # noqa: E402
from tests.conftest import oznacz_podmiot, oznacz_profil_vat  # noqa: E402
from tests.test_jpk_v7m import _zapisz_config  # noqa: E402


def test_punkty_wylaczen_sa_z_tresci_ustawy():
    opisy = dict(OPISY_PUNKTOW_WYLACZEN)

    # Pkt 6 to wycena i prace, nie wymiana; pkt 8 to czasowe u\u017cywanie do 24 miesi\u0119cy z zwolnieniem z cła.
    assert opisy["6"] == "Pkt 6: wycena albo prace na towarze"
    assert "do 24 miesięcy" in opisy["8"]
    assert "zwolnienie z cła" in opisy["8"]
    assert "w celu świadczenia usług" in opisy["7"]


def test_dialog_zdarzenia_wysylki_startuje_bez_wartosci_domyslnych(qtbot):
    dialog = dialogi_ksef.CallOffZdarzenieDialog()
    qtbot.addWidget(dialog)

    assert dialog.parametry() == {
        "rodzaj": "", "id": "", "data": "", "wartosc": "", "powod": "", "nr_vat_wlasny": "",
    }


@pytest.fixture
def watek_z_wysylka(qtbot, tmp_path, pomost_zadan):
    """Baza z jedną wysyłką call-off 15 000 zł (10.01.2027), którą okno ma zamknąć częściowo."""
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    oznacz_profil_vat(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wysylka = rv_przemieszczenia.przygotuj_call_off(
        nazwa_nabywcy="Muster GmbH",
        nr_vat_nabywcy="DE987654321",
        nr_vat_wlasny="DE123456789",
        data_wysylki=date(2027, 1, 10),
        data_wprowadzenia=date(2027, 1, 10),
        wartosc=Decimal("15000"),
        adres_magazynu="Lagerstrasse 1, 10115 Berlin",
        opis="pompy hydrauliczne",
        ilosc="120 sztuk",
    )
    rv_przemieszczenia.zapisz_call_off(conn_setup, wysylka)
    conn_setup.commit()
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _zdarzenie_z_okna(qtbot, watek_z_wysylka, pomost_zadan, monkeypatch, *, rodzaj, data, wartosc, powod):
    """Otwiera ekran, wpisuje zdarzenie w dialogu i czeka na wynik polecenia z okna. Zwraca ścieżkę bazy."""
    cfg, watek, sciezka_bazy = watek_z_wysylka
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    def _exec(self) -> QDialog.DialogCode:
        # Dialog dostaje dokładnie te pola, które wpisuje użytkownik dla danego rodzaju; pozostałe są puste.
        self._rodzaj.setCurrentIndex(self._rodzaj.findData(rodzaj))
        self._id.setText("1")
        self._data.setText(data)
        self._wartosc.setText(wartosc)
        self._powod.setCurrentIndex(self._powod.findData(powod))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef.CallOffZdarzenieDialog, "exec", _exec)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_CALL_OFF_ZDARZENIE,
    ):
        ekran._przycisk_call_off_zdarzenie.click()
    return sciezka_bazy


@pytest.mark.parametrize(
    ("rodzaj", "data", "wartosc", "powod", "dzisiaj", "zdarzenia", "przemieszczenia", "dokument"),
    [
        # Przejęcie: tylko zdarzenie, bez WDT. 4000 z 15 000 zł; reszta 11 000 zł zostaje w wysyłce.
        ("przejecie", "2027-08-15", "4000,00", "", date(2027, 9, 1),
         [("przejecie", "2027-08-15", "4000.00")], [], None),
        # Powrót: tylko zdarzenie w ewidencji, bez WDT.
        ("powrot", "2027-08-15", "4000,00", "", date(2027, 9, 1),
         [("powrot", "2027-08-15", "4000.00")], [], None),
        # Ustanie przed terminem: WDT z art. 13 ust. 3 dnia zdarzenia za 4000 zł; podstawa niesie powód.
        ("ustanie", "2027-08-15", "4000,00", "zbycie", date(2027, 9, 1),
         [], [("wdt", "2027-08-15", "4000.00", "art. 13 ust. 3 (art. 13k ust. 1, art. 13k ust. 2)", "WEW/2027/0001", 1)],
         "WEW/2027/0001"),
        # Rozliczenie po terminie: termin 10.01.2028, WDT dnia 11.01.2028 za całe 15 000 zł.
        ("rozlicz", "2028-01-11", "", "", date(2028, 1, 31),
         [], [("wdt", "2028-01-11", "15000.00", "art. 13 ust. 3 (art. 13l ust. 1)", "WEW/2028/0001", 1)],
         "WEW/2028/0001"),
    ],
)
def test_zdarzenie_wysylki_z_okna_wykonuje_wlasciwe_polecenie(
    qtbot, watek_z_wysylka, pomost_zadan, monkeypatch, zapadka_okien_bledu,
    rodzaj, data, wartosc, powod, dzisiaj, zdarzenia, przemieszczenia, dokument,
):
    if dzisiaj is not None:
        monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: dzisiaj)
    sciezka_bazy = _zdarzenie_z_okna(
        qtbot, watek_z_wysylka, pomost_zadan, monkeypatch,
        rodzaj=rodzaj, data=data, wartosc=wartosc, powod=powod,
    )

    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    tekst = zapadka_okien_bledu.statyczne[0].tekst
    if dokument is None:
        assert "Dokument:" not in tekst
    else:
        assert f"Dokument: {dokument}." in tekst
    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT rodzaj, data, wartosc FROM rejestr_vat_call_off_zdarzenie").fetchall(),
    ) == zdarzenia
    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT rodzaj, data_przemieszczenia, wartosc, podstawa, dowod_sprzedazy, call_off_id "
            "FROM rejestr_vat_przemieszczenie"
        ).fetchall(),
    ) == przemieszczenia


def test_lista_call_off_pokazuje_numer_zdarzenia_wysylki_zamknietej(
    qtbot, watek_z_wysylka, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """E029 niska: przejęcie całej wysyłki (15 000 zł, 15.01.2027) zamyka ją, więc znika z „Otwarte wysyłki”. Numer
    zdarzenia z tej wysyłki idzie do anulowania przejęcia, a CLI i strona podają go z `zdarzenia_call_off`, który obejmuje
    też wysyłki zamknięte. Przed poprawką okno tego nie pokazywało. Data dzisiejsza podmieniona na 1.02.2027, bo
    przejęcie z przyszłości odmawia."""
    cfg, watek, sciezka_bazy = watek_z_wysylka
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 2, 1))
    conn = db.polacz(sciezka_bazy)
    try:
        [wysylka] = rv_przemieszczenia.otwarte(conn)
        rv_przemieszczenia.przejecie(conn, call_off_id=wysylka.id, data=date(2027, 1, 15))
        conn.commit()
        [zdarzenie] = rv_przemieszczenia.zdarzenia_call_off(conn)
        assert rv_przemieszczenia.otwarte(conn) == ()
    finally:
        conn.close()

    stan = StanAplikacji(rok_domyslny=2027, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_CALL_OFF_LISTA,
        ekran_modul._POL_CALL_OFF_LISTA_ZDARZEN,
        timeout=10000,
    ):
        ekran._lista_call_off()

    def okna_listy() -> list:
        return [w for w in zapadka_okien_bledu.statyczne if w.tytul == "Otwarte wysyłki call-off"]

    qtbot.waitUntil(lambda: len(okna_listy()) == 1, timeout=5000)
    assert "Brak otwartych wysyłek call-off." in okna_listy()[0].tekst
    assert f"zdarzenie {zdarzenie.id} (wysyłka {wysylka.id}): przejecie 2027-01-15" in okna[0].tekst


def test_wysylka_call_off_z_okna_zapisuje_adres_opis_i_ilosc(
    qtbot, watek_z_wysylka, pomost_zadan, monkeypatch,
):
    """Dialog zbiera adres magazynu, opis i ilość (art. 109 ust. 11c). Okno ma je przekazać do `polecenia.zapisz_call_off`,
    a nie tylko zebrać: bez tego każda wysyłka z okna kończy się błędem."""
    cfg, watek, sciezka_bazy = watek_z_wysylka
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    def _exec(self) -> QDialog.DialogCode:
        self._nabywca.setText("Muster GmbH")
        self._nr_vat_nabywcy.setText("DE987654321")
        self._nr_vat_wlasny.setText("DE123456789")
        self._data_wysylki.setText("2027-02-01")
        self._data_wprowadzenia.setText("2027-02-01")
        self._wartosc.setText("2000,00")
        self._adres_magazynu.setText("Hauptstrasse 5, 80331 München")
        self._opis.setText("zawory kulowe")
        self._ilosc.setText("40 sztuk")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef.CallOffDialog, "exec", _exec)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_CALL_OFF,
    ):
        ekran._przycisk_call_off.click()
    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT adres_magazynu, opis, ilosc FROM rejestr_vat_call_off WHERE wartosc = '2000.00'"
        ).fetchall(),
    ) == [("Hauptstrasse 5, 80331 München", "zawory kulowe", "40 sztuk")]
